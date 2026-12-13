"""No-LLM checks for the request parser: prompt examples are valid and grounded; grounding catches fabrications."""
import json
import re

from campaign_agent.models import QuestionParse
from campaign_agent.parser import PROMPT_PATH, grounding_errors, system_prompt


def _examples():
    text = PROMPT_PATH.read_text(encoding="utf-8")
    return [(m.group(1), json.loads(m.group(2)))
            for m in re.finditer(r"Question: (.+?)\n\nOutput:\n(\{.+?\})\n", text, re.DOTALL)]


def test_prompt_has_schema_and_three_valid_grounded_examples():
    assert "{{OUTPUT_SCHEMA}}" not in system_prompt() and '"suspicious_instructions"' in system_prompt()
    ex = _examples()
    assert len(ex) == 3
    for question, out in ex:
        assert grounding_errors(QuestionParse.model_validate(out), question) == []


def test_grounding_flags_fabrications():
    question, out = _examples()[0]
    out["contribution_terms"][0]["usd_per_outcome"] = 21                     # number not in its quote
    out["contribution_terms"][1]["ad_id"] = "ad_99"                          # ID not in question
    out["asks"][0]["quote"]["text"] = "Which product should lead?"           # paraphrase, not verbatim
    out["named_markets"] = ["Chicago"]
    out["min_confirmed_outcomes_unproven"] = 5
    out["secondary_definition_note"] = "Apply the limit to retained orders."  # paraphrase
    errs = grounding_errors(QuestionParse.model_validate(out), question)
    assert len(errs) == 6, errs
    for frag in ("21 not in its quote", "ad_99 not in question", "quote not verbatim", "'Chicago'", "min_confirmed",
                 "secondary_definition_note"):
        assert any(frag in e for e in errs), frag


def test_grounding_tolerates_typographic_quotes():
    out = QuestionParse.model_validate({"asks": [{"kind": "allocate", "detail": "d", "quote": {
        "source_id": "question", "text": "Credit the merchant's first checkout"}}]})
    assert grounding_errors(out, "Credit the merchant’s first  checkout on the link.") == []


def test_note_reader_sees_only_visible_numeric_notes_and_grounds_each_term():
    from datetime import date

    from campaign_agent.models import (
        AdLimitRecord,
        NoteTermDraft,
        Quote,
        RequestColumns,
    )
    from campaign_agent.parser import (
        NOTE_PROMPT_PATH,
        note_grounding_errors,
        visible_notes,
    )

    def lim(lid, reason, reported):
        return AdLimitRecord(limit_id=lid, scope_id="s1", ad_id="ad_5", max_spend_usd=100.0, remaining_capacity=None,
                             effective_on=date(2026, 7, reported), reported_on=date(2026, 7, reported), reason=reason)
    row = RequestColumns(case_id="t", campaign_id="c", question="q", as_of=date(2026, 7, 24),
                         decision_deadline=date(2026, 7, 26), budget_usd=100, objective="net_value",
                         success_event="order", outcome_value_usd=None, incentive_cost_usd=None,
                         secondary_metric="m", secondary_operator="<=", secondary_limit_pct=5)
    signed = lim("l1", "Signed terms. Contribution is $9.20 per qualifying order.", 23)
    later = lim("l2", "Next-cycle revision: contribution $11.45. Not approved for the current booking.", 25)
    words = lim("l3", "Earlier provisional quote. The signed quote supersedes it.", 20)
    assert visible_notes(row, [signed, later, words]) == [signed]          # l2 after as_of, l3 has no number

    def t(amount, text, ad="ad_5", src="l1"):
        return NoteTermDraft(limit_id="l1", ad_id=ad, term_type="contribution_per_outcome", amount=amount,
                             status="signed", indivisible=False, quote=Quote(source_id=src, text=text))
    assert note_grounding_errors(t(9.2, "Contribution is $9.20 per qualifying order"), signed) == []
    assert "not in its quote" in note_grounding_errors(t(9.0, "Contribution is $9.20"), signed)[0]
    assert "not verbatim" in note_grounding_errors(t(9.2, "Contribution of $9.20"), signed)[0]
    assert len(note_grounding_errors(t(9.2, "$9.20", ad="ad_6", src="question"), signed)) == 2
    assert note_grounding_errors(t(9.2, "$9.20"), None)[0].endswith("not one of the notes sent")

    m = re.search(r"Output:\n(\{.+\})", NOTE_PROMPT_PATH.read_text(encoding="utf-8"), re.DOTALL)
    from campaign_agent.models import NoteParse
    assert len(NoteParse.model_validate_json(m.group(1)).terms) == 2


def test_allocation_is_on_the_table_whenever_budget_is_positive():
    from campaign_agent.models import RequestSpec
    question, out = _examples()[2]                                       # asks: benchmark_check + allocate
    out["asks"] = [a for a in out["asks"] if a["kind"] != "allocate"]
    cols = {"case_id": "t", "campaign_id": "c", "question": question, "as_of": "2026-08-04",
            "decision_deadline": "2026-08-05", "budget_usd": 50, "objective": "cost_per_outcome",
            "success_event": "e", "outcome_value_usd": None, "incentive_cost_usd": None, "secondary_metric": "m",
            "secondary_operator": "<=", "secondary_limit_pct": 5}
    assert RequestSpec(**out, columns=cols).allocation_on_table
    assert not RequestSpec(**out, columns={**cols, "budget_usd": 0}).allocation_on_table


def test_logistics_grounding_accepts_words_zero_and_month_dates_and_flags_fabrications():
    from datetime import date

    from campaign_agent.models import AdLimitRecord, TestLogisticsDraft
    from campaign_agent.parser import logistics_grounding_errors
    note = AdLimitRecord(limit_id="l1", scope_id="s1", ad_id="ad_5", max_spend_usd=50.0, remaining_capacity=None,
                         effective_on=date(2026, 2, 1), reported_on=date(2026, 2, 1),
                         reason="Media is $12 per arm with no setup charge. Each arm needs 9 people, 18 per arm each "
                                "day. Allow two days for review. Start February 22. The start date is day zero.")
    good = {"limit_id": "l1", "ad_id": "ad_5", "option_name": None, "status": "signed",
            "per_arm_cost": {"value": 12, "quote": "$12 per arm"}, "total_cost": None,
            "setup_fee": {"value": 0, "quote": "no setup charge"},
            "required_per_arm": {"value": 9, "quote": "Each arm needs 9 people"}, "available_per_arm": None,
            "daily_assign_per_arm": {"value": 18, "quote": "18 per arm each day"},
            "review_days": {"value": 2, "quote": "Allow two days for review"},
            "earliest_start_date": {"value": "2026-02-22", "quote": "Start February 22"},
            "day_counting_rule_quote": "The start date is day zero."}
    assert logistics_grounding_errors(TestLogisticsDraft.model_validate(good), note) == []
    bad = {**good, "review_days": {"value": 3, "quote": "Allow two days for review"},
           "earliest_start_date": {"value": "2026-02-23", "quote": "Start February 22"},
           "setup_fee": {"value": 5, "quote": "no setup charge"}, "day_counting_rule_quote": "Day one is the start."}
    errs = logistics_grounding_errors(TestLogisticsDraft.model_validate(bad), note)
    assert len(errs) == 4, errs


def test_resolve_year_when_question_omits_it():
    from datetime import date

    from campaign_agent.parser import resolve_year
    a = date(2026, 1, 27)
    assert resolve_year(date(2027, 1, 31), a, "can both arms report by January 31?") == date(2026, 1, 31)
    assert resolve_year(date(2026, 1, 5), a, "by January 5") == date(2027, 1, 5)        # already past: next year
    assert resolve_year(date(2027, 1, 31), a, "by January 31, 2027") == date(2027, 1, 31)  # written year wins
