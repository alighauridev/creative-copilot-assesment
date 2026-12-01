"""Seed the ads table with synthetic data for a fictional footwear brand, "Kadam".

    python -m app.ads.seed            # seed only if the table is empty
    python -m app.ads.seed --reset    # replace all rows

Everything is synthetic. The creative (name, hook, CTA, format) is written by
hand so that some hooks deliberately break the sample brand guide
(samples/kadam-brand-guide.pdf). The numbers are generated from a fixed random
seed and per-ad targets for CTR and ROAS, so results are the same on every run.

Launch dates are relative to an anchor date (today by default, or
SEED_ANCHOR_DATE=YYYY-MM-DD) so that "last month" always has data. Campaign
months: Back to Campus = 3 months ago, Wedding Season = 2 months ago,
Winter Walks = last month, Year-End Sale = this month.
"""
from __future__ import annotations

import argparse
import calendar
import os
import random
from datetime import date, datetime

from ..config import settings
from ..db import migrate, q, q1, tx

# (ad_id, ad_name, campaign, format, duration_s, hook, cta, month_offset, ctr, roas)
# ctr / roas are generation targets; stored numbers are rounded, and every metric the
# app reports is recomputed from the stored columns.
ADS = [
    ("AD-0001", "Campus, 8am lecture", "Back to Campus", "image", None, "Your 8 a.m. lecture just got easier on your feet.", "Shop now", -3, 0.0142, 3.1),
    ("AD-0002", "Campus, hostel to library", "Back to Campus", "video", 22, "I wore these from hostel to library to dhaba.", "Find your size", -3, 0.0188, 3.6),
    ("AD-0003", "Campus, light sneaker", "Back to Campus", "image", None, "Light enough for the walk across campus.", "Shop now", -3, 0.0121, 2.7),
    ("AD-0004", "Campus, one pair all semester", "Back to Campus", "video", 28, "One pair, every class, all semester.", "See the collection", -3, 0.0167, 3.3),
    ("AD-0005", "Campus, pack light", "Back to Campus", "image", None, "You pack light. Your sneakers should too.", "Shop now", -3, 0.0109, 2.2),
    ("AD-0006", "Campus, range launch", "Back to Campus", "video", 35, "Our new campus range is finally here for every student in Pakistan.", "Buy now", -3, 0.0094, 1.8),
    ("AD-0007", "Campus, last chance", "Back to Campus", "image", None, "LAST CHANCE: campus sneakers before they're gone!", "Shop now", -3, 0.0291, 1.7),
    ("AD-0008", "Campus, zero blisters", "Back to Campus", "video", 19, "Three cities, one semester, zero blisters.", "Find your size", -3, 0.0201, 3.9),
    ("AD-0009", "Campus, walk in confident", "Back to Campus", "image", None, "Walk in like you already passed.", "See the collection", -3, 0.0133, 2.9),
    ("AD-0010", "Wedding, baraat dancing", "Wedding Season", "video", 30, "Dance all night at the baraat, comfortably.", "Shop now", -2, 0.0176, 4.1),
    ("AD-0011", "Wedding, mehndi to walima khussa", "Wedding Season", "image", None, "Khussas that go from mehndi to walima.", "See the collection", -2, 0.0158, 3.4),
    ("AD-0012", "Wedding, customer testimonial", "Wedding Season", "video", 26, "I almost returned them, then the dholki started.", "Shop now", -2, 0.0219, 4.4),
    ("AD-0013", "Wedding, comfortable heels", "Wedding Season", "image", None, "The most comfortable heels you will ever own.", "Shop now", -2, 0.0172, 2.6),
    ("AD-0014", "Wedding, a seat for your feet", "Wedding Season", "video", 24, "Your feet deserve a seat at the wedding too.", "Find your size", -2, 0.0149, 3.0),
    ("AD-0015", "Wedding, shoes killing your feet", "Wedding Season", "video", 21, "Are your wedding shoes killing your feet?", "Shop now", -2, 0.0271, 2.3),
    ("AD-0016", "Wedding, gold detail", "Wedding Season", "image", None, "Gold detail, soft sole, all night long.", "See the collection", -2, 0.0127, 3.2),
    ("AD-0017", "Wedding, sizes running out", "Wedding Season", "video", 40, "Hurry, wedding season is here and sizes are running out fast!", "Order today", -2, 0.0228, 1.5),
    ("AD-0018", "Wedding, guest who never sits", "Wedding Season", "image", None, "Made for the guest who never sits down.", "Shop now", -2, 0.0139, 3.7),
    ("AD-0019", "Wedding, first rasm to last photo", "Wedding Season", "video", 18, "From the first rasm to the last photo.", "Learn more", -2, 0.0118, 2.8),
    ("AD-0020", "Winter, fog outside", "Winter Walks", "video", 27, "Fog outside, warm feet inside.", "Shop now", -1, 0.0196, 4.6),
    ("AD-0021", "Wedding, three days of functions", "Wedding Season", "image", None, "My feet survived three days of shaadi functions.", "Shop now", -1, 0.0262, 3.2),
    ("AD-0022", "Winter, Mall Road at dawn", "Winter Walks", "video", 25, "You walk the Mall Road at dawn. We keep up.", "Find your size", -1, 0.0184, 5.1),
    ("AD-0023", "Winter, Lahore-tested", "Winter Walks", "image", None, "Wool-lined, rain-ready, Lahore-tested.", "Shop now", -1, 0.0151, 3.8),
    ("AD-0024", "Winter, school runs", "Winter Walks", "video", 32, "Winter mornings, school runs, chai stops.", "Find your size", -1, 0.0137, 2.4),
    ("AD-0025", "Winter, guaranteed warm", "Winter Walks", "image", None, "GUARANTEED warm feet or your money back", "Shop now", -1, 0.0213, 1.9),
    ("AD-0026", "Winter, best boots in Lahore", "Winter Walks", "image", None, "Kadam makes the best winter boots in Lahore.", "Shop now", -1, 0.0249, 2.8),
    ("AD-0027", "Winter, two pairs of socks", "Winter Walks", "video", 20, "I stopped wearing two pairs of socks.", "Shop now", -1, 0.0178, 4.2),
    ("AD-0028", "Winter, coldest week", "Winter Walks", "image", None, "Your boots for the coldest week of the year.", "See the collection", -1, 0.0124, 3.5),
    ("AD-0029", "Winter, Murree weekend", "Winter Walks", "video", 29, "Murree weekend? Pack these.", "Grab yours", -1, 0.0207, 1.6),
    ("AD-0030", "Winter, warm feet", "Winter Walks", "video", 23, "Cold mornings start with warm feet.", "Shop now", -1, 0.0238, 4.9),
    ("AD-0031", "Year-end, pairs you saved", "Year-End Sale", "image", None, "Year-end sale on the pairs you saved all year.", "Shop now", 0, 0.0161, 3.3),
    ("AD-0032", "Year-end, treat your feet", "Year-End Sale", "video", 24, "Treat your feet before the year ends.", "See the collection", 0, 0.0144, 2.9),
    ("AD-0033", "Year-end, biggest sale", "Year-End Sale", "image", None, "Don't miss the biggest sale of the year!", "Buy now", 0, 0.0226, 2.0),
    ("AD-0034", "Year-end, dad's boots", "Year-End Sale", "video", 30, "I bought my dad the boots he kept borrowing.", "Shop now", 0, 0.0192, 4.0),
    ("AD-0035", "Year-end, right foot", "Year-End Sale", "image", None, "Your new year starts on the right foot.", "Shop now", 0, 0.0131, 3.1),
    ("AD-0036", "Year-end, one last time", "Year-End Sale", "video", 22, "Every pair, every size, one last time this year.", "Find your size", 0, 0.0169, 2.5),
]


def _month_start(anchor: date, offset: int) -> date:
    y, m = anchor.year, anchor.month + offset
    while m < 1:
        y, m = y - 1, m + 12
    return date(y, m, 1)


def build_rows(anchor: date, seed: int = 42) -> list[dict]:
    rnd = random.Random(seed)
    rows = []
    for ad_id, name, campaign, fmt, dur, hook, cta, off, ctr, roas in ADS:
        start = _month_start(anchor, off)
        last_day = calendar.monthrange(start.year, start.month)[1]
        if off == 0:
            last_day = max(1, anchor.day)
        launched = start.replace(day=rnd.randint(1, last_day))
        impressions = rnd.randrange(150_000, 620_000, 1_000)
        clicks = round(impressions * ctr)
        purchases = max(3, round(clicks * rnd.uniform(0.010, 0.032)))
        revenue = round(purchases * rnd.uniform(3_500, 9_000), -2)
        spend = round(revenue / (roas * rnd.uniform(0.94, 1.06)), -2)  # noise, so ROAS values are not round targets
        rows.append({"ad_id": ad_id, "ad_name": name, "campaign": campaign, "format": fmt, "duration_s": dur, "hook": hook,
                     "cta": cta, "launched_on": launched, "spend": spend, "impressions": impressions, "clicks": clicks,
                     "purchases": purchases, "revenue": revenue})
    return rows


def anchor_date() -> date:
    raw = os.environ.get("SEED_ANCHOR_DATE")
    return date.fromisoformat(raw) if raw else datetime.now(settings.timezone).date()


def seed(reset: bool = False) -> int:
    migrate()
    if not reset and q1("select count(*) as n from ads")["n"]:
        return 0
    rows = build_rows(anchor_date())
    with tx() as c:
        c.execute("delete from ads")
        c.cursor().executemany(
            """insert into ads (ad_id, ad_name, campaign, format, duration_s, hook, cta, launched_on, spend, impressions, clicks, purchases, revenue)
               values (%(ad_id)s, %(ad_name)s, %(campaign)s, %(format)s, %(duration_s)s, %(hook)s, %(cta)s, %(launched_on)s,
                       %(spend)s, %(impressions)s, %(clicks)s, %(purchases)s, %(revenue)s)""", rows)
    return len(rows)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true")
    n = seed(ap.parse_args().reset)
    print(f"seeded {n} ads" if n else "ads already seeded (use --reset to replace)")
    print(q("select campaign, count(*) as ads, min(launched_on) as first, max(launched_on) as last from ads group by 1 order by 3"))
