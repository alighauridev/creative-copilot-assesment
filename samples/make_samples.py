"""Generate the sample uploads: a brand guide (PDF) and a campaign brief (text).

    backend/.venv/bin/python samples/make_samples.py

Both are synthetic, written for this project, for the fictional brand Kadam.
The brand guide deliberately says nothing about discounts, so the agent can be
tested on saying "the guide doesn't cover that" instead of inventing an answer.
"""
from pathlib import Path

import pymupdf

HERE = Path(__file__).parent

GUIDE = """
<h1>Kadam Brand Guide</h1>
<p class="meta">Version 3.2 &middot; Marketing team &middot; Synthetic sample written for Creative Copilot</p>

<h2>1. Who we are</h2>
<p>Kadam makes everyday footwear for people who walk their cities: students crossing campus, guests on their feet through
three days of wedding functions, parents on the school run in the winter fog. Our promise is comfort you can walk on all day.</p>

<h2>2. Voice and tone</h2>
<p>We sound like a friend who happens to know a lot about shoes: warm, plain-spoken and a little witty. We never shout.</p>
<p>Speak to one person. Use "you" and "your". Customer testimonials may use "I".</p>
<p>Keep sentences short. Everyday Urdu words such as yaar, shaadi or dholki are welcome where they are natural, but do not
write whole sentences in Urdu inside an English ad.</p>

<h2>3. Writing ad hooks</h2>
<p>The hook is the first line spoken or shown in an ad. It decides whether someone keeps watching, so it has the strictest rules.</p>
<p><b>Rule H1. Ten words or fewer.</b> If it needs more, it is two lines, and the second belongs later in the ad.</p>
<p><b>Rule H2. Start with the customer, not with us.</b> Open with the person or their moment. Never open with "Kadam", "We" or "Our".</p>
<p><b>Rule H3. Do not open with a question.</b> Statements stop the scroll better for us, and questions read as clickbait.</p>
<p><b>Rule H4. No capitals for emphasis and no exclamation marks.</b> No words in ALL CAPS. Confidence comes from the words, not the punctuation.</p>
<p><b>Rule H5. No claims we cannot prove.</b> Do not use "best", "No. 1", "most comfortable", "guaranteed" or "perfect".</p>
<p><b>Rule H6. No pressure or false urgency.</b> Do not use "last chance", "hurry", "don't miss", "before it's gone" or "running out".</p>
<p>Good hooks: "My feet survived three days of shaadi functions." "Fog outside, warm feet inside."</p>

<h2>4. Calls to action</h2>
<p>Approved calls to action: Shop now, Find your size, See the collection, Learn more.</p>
<p>Not approved: Buy now, Order today, Grab yours, or any call to action with an exclamation mark.</p>

<h2>5. Video ads</h2>
<p>Show the shoe within the first 2 seconds. Put burned-in captions on every video, because most are watched with the sound off.</p>
<p>The ideal length is 15 to 30 seconds. Never go longer than 45 seconds. End on the logo card for the final 2 seconds.</p>

<h2>6. Visual identity</h2>
<p>Logo: keep clear space around it equal to the height of the K. Never stretch it, recolour it or place it on a busy photo.</p>
<p>Colours: Clay #C2643B is the primary colour, Chalk #F4EFE6 the background and Ink #1F2421 the text colour.</p>
<p>Type: Fraunces for headlines and Inter for body text.</p>
<p>Photography: real streets, real people and natural light. No plain studio backgrounds for lifestyle ads.</p>

<h2>7. Claims and legal</h2>
<p>A comfort claim must be backed by a customer quote or an internal wear test. Name materials exactly as the product page does:
say "wool-lined" only if the lining is wool. Never compare Kadam with a named competitor.</p>
"""

CSS = """
body { font-family: sans-serif; font-size: 10.5pt; line-height: 1.45; color: #1F2421; }
h1 { font-size: 22pt; margin-bottom: 2pt; }
h2 { font-size: 14pt; margin-top: 14pt; margin-bottom: 4pt; }
.meta { font-size: 9pt; color: #666; }
p { margin-bottom: 6pt; }
"""

BRIEF = """# Winter Walks: campaign brief

Synthetic sample written for Creative Copilot. Brand: Kadam (fictional).

## Objective
Grow sales of the wool-lined boot and the rain-ready sneaker in Lahore, Islamabad and Murree during the first cold weeks of winter.

## Audience
Working adults and parents aged 25 to 45 who walk part of their commute, do school runs or travel north for winter weekends.

## Key message
Warm, dry feet on the coldest mornings, in shoes that still look good at the office.

## Budget and targets
Total media budget: PKR 2,800,000 across about ten ads.
Target return on ad spend (ROAS): 3.0 or higher for every ad.
Target cost per purchase: under PKR 1,800.
An ad below 2.0 ROAS after its first two weeks should be paused.

## Creative requirements
Every hook must follow the brand guide. At least half the ads should be video.
Show fog, rain or early-morning light in the first scene.
Use "Shop now" or "Find your size" as the call to action.

## Channels
Instagram and Facebook feed and Reels, YouTube Shorts.

## Flight
Four weeks, starting in the first week of the month.
"""


def main():
    story = pymupdf.Story(html=GUIDE, user_css=CSS)
    out = HERE / "kadam-brand-guide.pdf"
    writer = pymupdf.DocumentWriter(str(out))
    more = True
    while more:
        dev = writer.begin_page(pymupdf.paper_rect("a4"))
        more, _ = story.place(pymupdf.paper_rect("a4") + (60, 60, -60, -60))
        story.draw(dev)
        writer.end_page()
    writer.close()
    (HERE / "winter-walks-brief.md").write_text(BRIEF.lstrip())
    print("wrote", out.name, f"({pymupdf.open(out).page_count} pages)", "and winter-walks-brief.md")


if __name__ == "__main__":
    main()
