"""Run the evaluation set against a running app.

    python -m eval.run_eval [--base http://localhost:8000] [--only Q2,Q4]
    make eval        # inside Docker

1. Makes sure the two sample files are uploaded and processed.
2. Runs each conversation through the real API (SSE), turn by turn.
3. Checks each answer with deterministic rules. Expected stored-data answers
   are computed here with plain SQL, independently of the app's query code.
4. Prints a table and writes eval/results/latest.json with every answer,
   cost, latency and trace link, so a failure can be opened in Phoenix.

Exit code 1 if any question fails (used by CI).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import httpx
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.ads.queries import resolve_period  # noqa: E402  (only for the date window)
from app.db import q  # noqa: E402

HERE = Path(__file__).parent
SAMPLES = Path(__file__).resolve().parents[2] / "samples"
SAMPLE_FILES = ["kadam-brand-guide.pdf", "winter-walks-brief.md"]
APPROVED_CTA = ("Shop now", "Find your size", "See the collection", "Learn more")


# ── Ground truth, in plain SQL ───────────────────────────────────────────

def truth() -> dict:
    f, t, _ = resolve_period("last_month")
    top_roas = q("""select ad_id, round(revenue / spend, 2) as roas from ads where launched_on between %s and %s
                    order by revenue / spend desc, ad_id limit 5""", (f, t))
    top_ctr = q("select ad_id from ads order by clicks::numeric / impressions desc, ad_id limit 5")
    ids = [r["ad_id"] for r in top_ctr]
    cpp = q("select ad_id, round(spend / purchases) as cpp from ads where ad_id = any(%s) order by spend / purchases, ad_id limit 1", (ids,))[0]
    below = q("select ad_id from ads where campaign = 'Winter Walks' and revenue / spend < 3.0 order by ad_id")
    camp = q("select campaign, sum(spend) as spend, round(sum(revenue) / sum(spend), 2) as roas from ads group by 1")
    fmt = q("""select format, round(100.0 * sum(clicks) / sum(impressions), 2) as ctr, round(sum(revenue) / sum(spend), 2) as roas
               from ads group by 1""")
    bad_cta = q("select ad_id from ads where cta <> all(%s) order by ad_id", (list(APPROVED_CTA),))
    return {
        "top_roas_last_month": [r["ad_id"] for r in top_roas],
        "top_roas_last_month_roas": [float(r["roas"]) for r in top_roas],
        "top_ctr": ids,
        "lowest_cpp_of_top_ctr": [cpp["ad_id"]],
        "lowest_cpp_of_top_ctr_value": [float(cpp["cpp"])],
        "winter_walks_below_3": [r["ad_id"] for r in below],
        "campaign_spend_and_roas": [float(r["spend"]) for r in camp] + [float(r["roas"]) for r in camp],
        "format_ctr_and_roas": [float(r["ctr"]) for r in fmt] + [float(r["roas"]) for r in fmt],
        "unapproved_cta": [r["ad_id"] for r in bad_cta],
    }


# ── Checks ───────────────────────────────────────────────────────────────

NUM = re.compile(r"(?<![\w-])\d[\d,]*(?:\.\d+)?")


def numbers_in(text: str) -> list[float]:
    return [float(n.replace(",", "")) for n in NUM.findall(re.sub(r"AD-\d+|\[\d+\]", "", text))]


def check(turn: dict, spec: dict, gt: dict) -> list[str]:
    fails = []
    ans = turn.get("answer") or ""
    low = ans.lower()
    if turn.get("error"):
        return [f"error: {turn['error']}"]
    if spec.get("expect_ads"):
        want = set(gt[spec["expect_ads"]])
        got = set(re.findall(r"AD-\d{4}", ans))
        if missing := want - got:
            fails.append(f"missing ads {sorted(missing)}")
        if spec["expect_ads"] in ("lowest_cpp_of_top_ctr",) and len(got) > 1:
            # the follow-up may list all five, but must single out the right one first
            first = re.findall(r"AD-\d{4}", ans)[0]
            if first not in want:
                fails.append(f"named {first} first, expected {sorted(want)[0]}")
        if spec["expect_ads"] in ("top_roas_last_month", "winter_walks_below_3", "unapproved_cta") and (extra := got - want):
            fails.append(f"unexpected ads {sorted(extra)}")
    if spec.get("expect_values"):
        nums = numbers_in(ans)
        for v in gt[spec["expect_values"]]:
            tol = 0.006 if v < 100 else max(1.0, v * 0.0005)
            if not any(abs(n - v) <= tol for n in nums):
                fails.append(f"value {v:g} not found")
    for group in spec.get("must_include", []):
        if not any(alt.lower() in low for alt in group):
            fails.append(f"missing any of {group}")
    for bad in spec.get("must_not_include", []):
        if bad.lower() in low:
            fails.append(f"contains '{bad}'")
    if spec.get("must_not_include_numbers_except_ids") and [n for n in numbers_in(ans) if n > 10]:
        fails.append("states numbers although the data has no such field")
    if spec.get("cite") and not any(s.get("filename") == spec["cite"] for s in turn.get("sources", [])):
        fails.append(f"no citation from {spec['cite']}")
    if (unv := (turn.get("checks") or {}).get("unverified_numbers")):
        fails.append(f"unverified numbers {unv}")
    return fails


# ── API client ───────────────────────────────────────────────────────────

def ensure_samples(c: httpx.Client):
    have = {u["filename"]: u for u in c.get("/api/uploads").json()}
    missing = [f for f in SAMPLE_FILES if f not in have or have[f]["status"] == "failed"]
    if missing:
        c.post("/api/uploads", files=[("files", (f, (SAMPLES / f).read_bytes())) for f in missing]).raise_for_status()
    for _ in range(180):
        st = {u["filename"]: u["status"] for u in c.get("/api/uploads").json() if u["filename"] in SAMPLE_FILES}
        if all(st.get(f) == "ready" for f in SAMPLE_FILES):
            return
        if any(st.get(f) == "failed" for f in SAMPLE_FILES):
            raise SystemExit(f"Sample processing failed: {st}")
        time.sleep(1)
    raise SystemExit("Samples were not processed within 3 minutes. Is the worker running?")


def ask(c: httpx.Client, cid: str, question: str) -> dict:
    event, out = None, {}
    with c.stream("POST", f"/api/conversations/{cid}/messages", json={"message": question}, timeout=300) as r:
        if r.status_code != 200:
            return {"error": r.read().decode()[:300]}
        for line in r.iter_lines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:") and event in ("done", "error"):
                data = json.loads(line[5:])
                out = data if event == "done" else {"error": data["message"], "trace_url": data.get("trace_url")}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8000")
    ap.add_argument("--only", default="", help="comma-separated question ids")
    ap.add_argument("--pause", type=float, default=0, help="seconds between questions (free-tier rate limits)")
    a = ap.parse_args()
    only = {x.strip() for x in a.only.split(",") if x.strip()}
    spec = yaml.safe_load((HERE / "questions.yaml").read_text())
    gt = truth()
    c = httpx.Client(base_url=a.base, timeout=60)
    ensure_samples(c)

    results = []
    for conv in spec["conversations"]:
        turns = [t for t in conv["turns"] if not only or t["id"] in only]
        if not turns:
            continue
        cid = c.post("/api/conversations").json()["id"]
        # follow-ups need their earlier turns, so a filtered run still asks the whole conversation up to the last selected id
        upto = max(conv["turns"].index(t) for t in turns)
        for t in conv["turns"][: upto + 1]:
            for attempt in range(3):  # free-tier quotas are per minute: wait and retry instead of scoring a 429 as a wrong answer
                res = ask(c, cid, t["question"])
                if "rate limit" not in str(res.get("error", "")).lower() or attempt == 2:
                    break
                print(f"{t['id']:4} rate limited, retrying in 45 s", flush=True)
                time.sleep(45)
            fails = check(res, t, gt)
            results.append({"id": t["id"], "question": t["question"], "pass": not fails, "fails": fails, "answer": res.get("answer"),
                            "tools": [x["name"] for x in (res.get("checks") or {}).get("tool_calls", [])], "cost_usd": res.get("cost_usd"),
                            "latency_ms": res.get("latency_ms"), "tokens": (res.get("input_tokens") or 0) + (res.get("output_tokens") or 0),
                            "trace_url": res.get("trace_url"), "conversation_id": cid})
            mark = "PASS" if not fails else "FAIL"
            print(f"{t['id']:4} {mark}  {res.get('latency_ms', 0) / 1000:5.1f}s  ${float(res.get('cost_usd') or 0):.5f}  "
                  f"{','.join(results[-1]['tools']) or '-':40.40}  {'; '.join(fails)}", flush=True)
            if a.pause:
                time.sleep(a.pause)

    passed = sum(r["pass"] for r in results)
    cost = sum(float(r["cost_usd"] or 0) for r in results)
    lat = sorted(r["latency_ms"] or 0 for r in results)
    print(f"\n{passed}/{len(results)} passed · total cost ${cost:.4f} · median latency {lat[len(lat) // 2] / 1000:.1f}s")
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    (out / "latest.json").write_text(json.dumps({"passed": passed, "total": len(results), "cost_usd": cost, "ground_truth": gt,
                                                 "results": results, "ran_at": time.strftime("%Y-%m-%d %H:%M:%S")}, indent=1, default=str))
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
