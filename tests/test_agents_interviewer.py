"""The interviewer's proposal schema and prompt (T1, #132). Synthetic text only."""

import json

import pytest
from support_agents import ASK, DONE

from specwalk.agents import gateway, interviewer
from specwalk.agents.gateway import Proposed, Rejected

SENTINEL_REQUEST = "SENTINEL-request-5b1e"
SENTINEL_ANSWER = "SENTINEL-answer-77c0"


def parsed(text: str):
    return gateway.parse(text, interviewer.Proposal)


def test_valid_ask_and_done_parse():  # the control for the table below
    ask, done = parsed(ASK), parsed(DONE)
    assert isinstance(ask, Proposed) and ask.proposal.action == "ask"
    assert ask.proposal.question == "Which teams will use it first?"
    assert isinstance(done, Proposed) and done.proposal.action == "done"
    assert done.proposal.question is None


NESTED = "[" * 100_000 + "]" * 100_000


@pytest.mark.parametrize(
    ("text", "detail"),
    [
        ("not json", "not_json"),
        ("```json\n" + ASK + "\n```", "not_json"),
        (NESTED, "not_json"),  # RecursionError in json.loads
        ('{"action": "ask", "question": "Q?", "extra": 1}', "unknown_field"),
        ("{}", "missing_field"),
        ('{"action": "ask"}', "invalid_value"),
        ('{"action": "ask", "question": "   "}', "invalid_value"),
        ('{"action": "done", "question": "Q?"}', "invalid_value"),
        ('{"action": "stop"}', "invalid_value"),
        ("[]", "invalid_value"),
        ('{"action": "ask", "question": 7}', "invalid_value"),
    ],
)
def test_malformed_outputs_give_their_details(text, detail):
    result = parsed(text)
    assert isinstance(result, Rejected) and result.detail == detail
    assert len(result.output_sha256) == 64 and text[:20] not in repr(result)


def test_the_question_length_boundary():
    def ask(n: int) -> str:
        return json.dumps({"action": "ask", "question": "q" * n})

    assert isinstance(parsed(ask(500)), Proposed)
    assert isinstance(parsed(ask(501)), Rejected)


def view(rejections: int = 0, transcript=()) -> interviewer.View:
    return interviewer.View(
        request=SENTINEL_REQUEST, transcript=tuple(transcript), left=5, rejections=rejections
    )


def test_messages_carry_only_template_request_and_transcript():
    plain = interviewer.messages(view())
    assert [m["role"] for m in plain] == ["system", "user"]
    assert plain[0]["content"] == interviewer.TEMPLATE[0]
    assert SENTINEL_REQUEST in plain[1]["content"] and SENTINEL_REQUEST not in plain[0]["content"]
    assert "Questions left: 5" in plain[1]["content"]
    assert interviewer.INVALID_NOTE not in plain[1]["content"]  # the control: no note at 0
    noted = interviewer.messages(view(rejections=1, transcript=[("Q one?", SENTINEL_ANSWER)]))
    assert interviewer.INVALID_NOTE in noted[1]["content"]
    assert "Q one?" in noted[1]["content"] and SENTINEL_ANSWER in noted[1]["content"]
    assert noted[0] == plain[0]


def test_braces_in_the_request_are_data_not_format_fields():
    text = interviewer.messages(
        interviewer.View(request="{left} {0} {", transcript=(), left=3, rejections=0)
    )[1]["content"]
    assert "{left} {0} {" in text


# --- audit A04, the gateway half: a repeated key is not a proposal ---

REPEATED = [
    '{"action": "bogus", "action": "done"}',  # the last key would win: a valid `done`
    '{"action": "ask", "question": "Q?", "question": "R?"}',
    '{"action": "done", "action": "done"}',  # even the same value twice
]


@pytest.mark.parametrize("text", REPEATED)
def test_a_repeated_key_is_not_json(text):
    result = parsed(text)
    assert isinstance(result, Rejected) and result.detail == "not_json"
    assert json.loads(text)  # the plant is valid JSON for the standard parser: only the hook bites


def test_the_same_proposals_without_a_repeat_parse():  # the control
    filled = '{"action": "done", "question": null}'  # strict output fills every field (ADR 0069)
    for text in ('{"action": "done"}', filled, '{"action": "ask", "question": "Q?"}'):
        assert isinstance(parsed(text), Proposed)
