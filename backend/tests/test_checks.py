from langchain_core.messages import HumanMessage, ToolMessage

from app.agent import checks

CHUNKS = {12: {"id": 12, "filename": "guide.pdf", "location": "guide.pdf · p. 1", "text": "Hooks: ten words or fewer."},
          15: {"id": 15, "filename": "guide.pdf", "location": "guide.pdf · p. 2", "text": "No exclamation marks."}}


def test_tags_become_numbered_references_in_order_of_first_use():
    text, sources, invalid = checks.render_citations("A [#c15]. B [#c12]. C again [#c15].", CHUNKS)
    assert text == "A [1]. B [2]. C again [1]."
    assert [s["id"] for s in sources] == [15, 12] and invalid == 0


def test_invented_tags_are_removed_and_counted():
    text, sources, invalid = checks.render_citations("Real [#c12]. Made up [#c999].", CHUNKS)
    assert text == "Real [1]. Made up."
    assert invalid == 1 and len(sources) == 1


def test_grouped_tags():
    text, _, _ = checks.render_citations("Both rules [#c12, #c15].", CHUNKS)
    assert text == "Both rules [1][2]."


def test_numbers_from_tools_are_verified_and_invented_ones_flagged():
    msgs = [HumanMessage("top 5 by ROAS"),
            ToolMessage("AD-0022 | PKR 215,000 | 5.10 | 1.84%", tool_call_id="1")]
    answer = "AD-0022 had ROAS 5.10, CTR 1.84% on PKR 215,000 spend; average ROAS was 4.37."
    assert checks.unverified_numbers(answer, msgs) == ["4.37"]


def test_ids_years_list_numbers_and_small_counts_are_ignored():
    msgs = [ToolMessage("nothing", tool_call_id="1")]
    answer = "1. AD-0030 launched in 2026 [1]\n2. Three of the 5 ads break a rule."
    assert checks.unverified_numbers(answer, msgs) == []
