"""The experiment proposer (T3, #134; ADR 0055): its schema, its prompt and its fixed notes."""

import json

import pytest

from specwalk.agents import experiment
from specwalk.agents.gateway import Proposed, Rejected, parse
from specwalk.rag import config
from specwalk.rag.diagnostics import BASELINE


def check(text: str):
    return parse(text, experiment.Proposal)


def test_a_catalogue_row_with_a_number_passes():
    outcome = check('{"intervention": "larger_top_k", "value": 8}')  # the control
    assert isinstance(outcome, Proposed) and outcome.proposal.value == 8
    assert isinstance(check('{"intervention": "reweight_fusion", "value": 2.5}'), Proposed)
    assert isinstance(check('{"intervention": "reweight_fusion", "value": 2}'), Proposed)


@pytest.mark.parametrize(
    "text",
    [
        '{"intervention": "larger_top_k", "value": 8.0}',  # a top-k is a whole number
        '{"intervention": "larger_top_k", "value": true}',
        '{"intervention": "reweight_fusion", "value": true}',
        '{"intervention": "reweight_fusion", "value": NaN}',
        '{"intervention": "reweight_fusion", "value": Infinity}',
        '{"intervention": "larger_top_k", "value": "8"}',
        '{"intervention": "top_k", "value": 8}',  # not in the catalogue
        '{"intervention": "larger_top_k"}',
        '{"value": 8}',
    ],
)
def test_a_malformed_proposal_is_invalid(text):
    outcome = check(text)
    assert isinstance(outcome, Rejected) and outcome.detail in {"invalid_value", "missing_field"}


def test_an_extra_field_is_unknown_and_non_json_is_not_json():
    extra = check('{"intervention": "larger_top_k", "value": 8, "reason": "x"}')
    assert isinstance(extra, Rejected) and extra.detail == "unknown_field"
    assert check("larger_top_k 8").detail == "not_json"  # type: ignore[union-attr]


def test_all_seven_catalogue_names_pass_the_schema_and_the_engine_refuses_five():
    names = ("parser_tier", "contextual_chunking", "reweight_fusion", "larger_top_k")
    names += ("query_decomposition", "graph_rag", "source_authority")
    for name in names:
        assert isinstance(check(json.dumps({"intervention": name, "value": 1})), Proposed), name
    assert sorted(set(names) - set(config.RUNNABLE)) == [
        "contextual_chunking",
        "graph_rag",
        "parser_tier",
        "query_decomposition",
        "source_authority",
    ]


def view(rejection=None) -> experiment.View:
    return experiment.View(5, 1.0, 1.0, 3, 15, 20, 4.0, rejection)


def test_the_messages_hold_the_baseline_numbers_and_the_caps_and_nothing_else():
    system, user = (m["content"] for m in experiment.messages(view()))
    assert "retrieval_top_k = 5" in user and "bm25_weight = 1.0" in user
    assert "3 of 15" in user and "at most 20" in user and "at most 4.0" in user
    assert "larger_top_k" in system and "reweight_fusion" in system
    for closed in ("graph_rag", "parser_tier", "contextual_chunking", "source_authority"):
        assert closed not in system + user  # the prompt offers only the two that run
    assert "{" not in user  # every placeholder was filled
    assert BASELINE.retrieval_top_k == 5 and config.CAPS["retrieval_top_k"] == 20


def test_each_rejection_code_has_its_own_fixed_note():
    notes = {
        None: "",
        "proposal_malformed": experiment.INVALID_NOTE,
        "intervention_unsupported": experiment.UNSUPPORTED_NOTE,
        "experiment_invalid": experiment.CHANGE_NOTE,
        "provenance_unseen": "",  # a scout code: no note here
    }
    for code, note in notes.items():
        user = experiment.messages(view(code))[1]["content"]
        assert user.endswith("\n" + note)
        others = {n for n in notes.values() if n and n != note}
        assert not any(other in user for other in others)
    assert len({experiment.INVALID_NOTE, experiment.UNSUPPORTED_NOTE, experiment.CHANGE_NOTE}) == 3
