from datetime import date

import pytest

from app.ads import queries
from app.ads.seed import ADS, build_rows
from app.db import q


def test_last_month_crosses_year_boundary():
    f, t, label = queries.resolve_period("last_month", ref=date(2027, 1, 15))
    assert (f, t) == (date(2026, 12, 1), date(2026, 12, 31))
    assert "December 2026" in label


def test_last_month_in_march_of_leap_year():
    f, t, _ = queries.resolve_period("last_month", ref=date(2028, 3, 1))
    assert (f, t) == (date(2028, 2, 1), date(2028, 2, 29))


def test_seed_is_deterministic_and_valid():
    a, b = build_rows(date(2026, 11, 30)), build_rows(date(2026, 11, 30))
    assert a == b and len(a) == len(ADS) >= 30
    for r in a:
        assert r["clicks"] <= r["impressions"] and r["purchases"] <= r["clicks"]
        assert (r["format"] == "video") == (r["duration_s"] is not None)


def test_roas_ranking_matches_a_plain_sql_calculation():
    res = queries.top_ads("roas", "desc", 5, "last_month")
    f, t, _ = queries.resolve_period("last_month")
    truth = q("""select ad_id from ads where launched_on between %s and %s
                 order by revenue / spend desc, ad_id limit 5""", (f, t))
    assert [r["ad_id"] for r in res["rows"]] == [r["ad_id"] for r in truth]


def test_metrics_are_computed_not_stored():
    r = queries.top_ads("ctr", "desc", 1)["rows"][0]
    assert float(r["ctr"]) == pytest.approx(r["clicks"] / r["impressions"])
    assert float(r["cost_per_purchase"]) == pytest.approx(float(r["spend"]) / r["purchases"])


def test_follow_up_by_ad_ids_and_ascending_order():
    top_ctr = [r["ad_id"] for r in queries.top_ads("ctr", "desc", 5)["rows"]]
    res = queries.top_ads("cost_per_purchase", "asc", 5, ad_ids=top_ctr)
    assert {r["ad_id"] for r in res["rows"]} == set(top_ctr)
    cpps = [float(r["cost_per_purchase"]) for r in res["rows"]]
    assert cpps == sorted(cpps)


def test_aggregate_roas_is_ratio_of_sums():
    row = queries.aggregate("none")["rows"][0]
    total = q("select sum(revenue) / sum(spend) as roas from ads")[0]["roas"]
    assert float(row["roas"]) == pytest.approx(float(total))


def test_unknown_metric_is_rejected():
    with pytest.raises(ValueError):
        queries.top_ads("revenue; drop table ads")


def test_cta_filters_match_sql():
    approved = ["Shop now", "find your size ", "See the collection", "Learn more"]
    got = sorted(r["ad_id"] for r in queries.top_ads("roas", "desc", 50, cta_not_in=approved)["rows"])
    want = sorted(r["ad_id"] for r in q("select ad_id from ads where lower(cta) not in ('shop now','find your size','see the collection','learn more')"))
    assert got == want and len(got) == 4
    assert {r["cta"] for r in queries.top_ads("roas", "desc", 50, cta_in=["SHOP NOW"])["rows"]} == {"Shop now"}
