"""Stored-data queries. Every number the agent reports comes from here, computed in SQL.

The model never writes SQL. It picks from a fixed set of metrics, filters and
periods, and the server turns them into a parameterised query. Relative periods
("last month") are resolved here, against the server clock, so the model does
no date arithmetic either.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Literal

from ..config import settings
from ..db import q

# Ratios use nullif so an ad with zero clicks/purchases gives NULL, not an error.
METRICS = {
    "roas": "revenue / nullif(spend, 0)",
    "ctr": "clicks::numeric / nullif(impressions, 0)",
    "cost_per_purchase": "spend / nullif(purchases, 0)",
    "cpc": "spend / nullif(clicks, 0)",
    "cpm": "spend * 1000 / nullif(impressions, 0)",
    "conversion_rate": "purchases::numeric / nullif(clicks, 0)",
    "aov": "revenue / nullif(purchases, 0)",
    "spend": "spend", "revenue": "revenue", "impressions": "impressions", "clicks": "clicks", "purchases": "purchases",
    "launched_on": "launched_on",
}
Metric = Literal["roas", "ctr", "cost_per_purchase", "cpc", "cpm", "conversion_rate", "aov", "spend", "revenue",
                 "impressions", "clicks", "purchases", "launched_on"]
Period = Literal["all_time", "this_month", "last_month", "last_7_days", "last_30_days", "last_90_days", "this_year", "custom"]
GroupBy = Literal["campaign", "format", "cta", "launch_month", "none"]
GROUPS = {"campaign": "campaign", "format": "format", "cta": "cta", "launch_month": "to_char(launched_on, 'YYYY-MM')", "none": "'all ads'"}

DEFINITIONS = {
    "roas": "revenue / spend", "ctr": "clicks / impressions", "cost_per_purchase": "spend / purchases",
    "cpc": "spend / clicks", "cpm": "spend / impressions x 1000", "conversion_rate": "purchases / clicks",
    "aov": "revenue / purchases",
}


def today() -> date:
    return datetime.now(settings.timezone).date()


def resolve_period(period: Period, date_from: str | None = None, date_to: str | None = None, ref: date | None = None) -> tuple[date | None, date | None, str]:
    """Return (from, to, label). Dates are inclusive and filter on launched_on."""
    t = ref or today()
    first_this = t.replace(day=1)
    if period == "all_time":
        return None, None, "all time"
    if period == "this_month":
        return first_this, t, f"this month ({first_this:%B %Y})"
    if period == "last_month":
        end = first_this - timedelta(days=1)
        return end.replace(day=1), end, f"last month ({end:%B %Y})"
    if period in ("last_7_days", "last_30_days", "last_90_days"):
        n = int(period.split("_")[1])
        return t - timedelta(days=n - 1), t, f"the last {n} days"
    if period == "this_year":
        return t.replace(month=1, day=1), t, f"this year ({t.year})"
    if period == "custom":
        f = date.fromisoformat(date_from) if date_from else None
        to = date.fromisoformat(date_to) if date_to else None
        return f, to, f"{f or 'the start'} to {to or 'today'}"
    raise ValueError(f"Unknown period: {period}")


def _where(period: Period, date_from, date_to, campaign, fmt, ad_ids, cta_in=None, cta_not_in=None) -> tuple[str, dict, str]:
    f, t, label = resolve_period(period, date_from, date_to)
    conds, p = [], {}
    if f:
        conds.append("launched_on >= %(from)s"); p["from"] = f
    if t:
        conds.append("launched_on <= %(to)s"); p["to"] = t
    if campaign:
        conds.append("campaign ilike %(campaign)s"); p["campaign"] = f"%{campaign}%"
    if fmt:
        conds.append("format = %(format)s"); p["format"] = fmt
    if ad_ids:
        conds.append("ad_id = any(%(ids)s)"); p["ids"] = [a.strip().upper() for a in ad_ids]
    if cta_in:  # exact, case-insensitive: "which ads use Shop now"
        conds.append("lower(trim(cta)) = any(%(cta_in)s)"); p["cta_in"] = [c.strip().lower() for c in cta_in]
    if cta_not_in:  # "which ads use a CTA that is not approved": pass the approved list
        conds.append("not (lower(trim(cta)) = any(%(cta_not_in)s))"); p["cta_not_in"] = [c.strip().lower() for c in cta_not_in]
    return ("where " + " and ".join(conds)) if conds else "", p, label


def top_ads(rank_by: Metric = "roas", order: Literal["desc", "asc"] = "desc", limit: int = 10, period: Period = "all_time",
            date_from: str | None = None, date_to: str | None = None, campaign: str | None = None,
            fmt: Literal["video", "image"] | None = None, ad_ids: list[str] | None = None,
            cta_in: list[str] | None = None, cta_not_in: list[str] | None = None) -> dict:
    if rank_by not in METRICS:
        raise ValueError(f"Unknown metric {rank_by!r}. Use one of: {', '.join(METRICS)}")
    where, p, label = _where(period, date_from, date_to, campaign, fmt, ad_ids, cta_in, cta_not_in)
    limit = max(1, min(int(limit), 50))
    direction = "asc" if order == "asc" else "desc"
    cols = ", ".join(f"{expr} as {name}" for name, expr in METRICS.items() if name not in ("launched_on",) and expr != name)
    rows = q(f"""select ad_id, ad_name, campaign, format, duration_s, hook, cta, launched_on, spend, impressions, clicks, purchases, revenue, {cols}
                 from ads {where}
                 order by {METRICS[rank_by]} {direction} nulls last, ad_id
                 limit {limit}""", p)
    total = q(f"select count(*) as n from ads {where}", p)[0]["n"]
    return {"rows": rows, "matched": total, "period": label, "rank_by": rank_by, "order": direction}


def aggregate(group_by: GroupBy = "campaign", period: Period = "all_time", date_from: str | None = None, date_to: str | None = None,
              campaign: str | None = None, fmt: Literal["video", "image"] | None = None, ad_ids: list[str] | None = None) -> dict:
    """Totals per group. Ratios are recomputed from the summed columns (sum of revenue / sum of spend),
    not averaged across ads."""
    where, p, label = _where(period, date_from, date_to, campaign, fmt, ad_ids)
    g = GROUPS[group_by]
    rows = q(f"""select {g} as "group", count(*) as ads, sum(spend) as spend, sum(revenue) as revenue, sum(impressions) as impressions,
                        sum(clicks) as clicks, sum(purchases) as purchases,
                        sum(revenue) / nullif(sum(spend), 0) as roas,
                        sum(clicks)::numeric / nullif(sum(impressions), 0) as ctr,
                        sum(spend) / nullif(sum(purchases), 0) as cost_per_purchase,
                        sum(spend) / nullif(sum(clicks), 0) as cpc,
                        sum(purchases)::numeric / nullif(sum(clicks), 0) as conversion_rate
                 from ads {where} group by 1 order by 1""", p)
    return {"rows": rows, "period": label, "group_by": group_by}


def fmt_row(r: dict) -> dict:
    """Round for display. Done once, here, so the model copies numbers rather than formatting them."""
    out = {}
    for k, v in r.items():
        if v is None:
            out[k] = None
        elif k in ("roas",):
            out[k] = f"{float(v):.2f}"
        elif k in ("ctr", "conversion_rate"):
            out[k] = f"{float(v) * 100:.2f}%"
        elif k in ("spend", "revenue", "cost_per_purchase", "cpc", "cpm", "aov"):
            out[k] = f"PKR {float(v):,.0f}"
        elif k in ("impressions", "clicks", "purchases", "ads"):
            out[k] = f"{int(v):,}"
        elif isinstance(v, date):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out
