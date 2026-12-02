"""Offline contract regressions against Linear's Agent Session protocol."""

import time

import pytest

from hermes_linear_agent.client import LinearGraphQLClient
from hermes_linear_agent.webhook import extract_context, is_stale_body_timestamp


@pytest.mark.parametrize("action,person", [("created", "creator-1"), ("prompted", "author-2")])
def test_sender_identity_uses_action_specific_schema_fields(action, person):
    payload = {
        "action": action,
        "organizationId": "workspace-1",
        "agentSession": {
            "id": "session-1",
            "creatorId": "creator-1",
            "issueId": "issue-1",
            "commentId": "comment-1",
            "issue": {"teamId": "team-1"},
        },
        "agentActivity": {"id": "activity-1", "userId": "author-2", "signal": "stop"},
    }
    context = extract_context(payload, {})
    assert context.actor_user_id == person
    assert context.workspace_id == "workspace-1"
    assert context.issue_id == "issue-1"
    assert context.comment_id == "comment-1"
    assert context.team_id == "team-1"


@pytest.mark.parametrize("timestamp", [None, "oops", float("nan"), float("inf"), 0, 1234])
def test_body_timestamp_fails_closed_even_with_current_header(timestamp):
    payload = {"webhookTimestamp": timestamp}
    headers = {"Linear-Timestamp": str(int(time.time() * 1000))}
    assert is_stale_body_timestamp(payload, headers)


def test_signed_body_timestamp_must_be_recent_in_milliseconds():
    now = time.time() * 1000
    assert not is_stale_body_timestamp({"webhookTimestamp": now}, {})
    assert is_stale_body_timestamp({"webhookTimestamp": now - 61_000}, {})
    assert is_stale_body_timestamp({"webhookTimestamp": now + 61_000}, {})


class CaptureClient(LinearGraphQLClient):
    def __init__(self):
        super().__init__("dummy")
        self.variables = None

    async def _mutate(self, mutation, variables, **kwargs):
        self.variables = variables
        return {"id": "activity-1"}


@pytest.mark.asyncio
async def test_select_uses_structured_options_and_continue_only_on_response():
    client = CaptureClient()
    await client.create_response(
        "session-1",
        "Choose",
        response_type="elicitation",
        signal="select",
        signal_metadata={"options": [{"value": "staging", "label": "Staging"}]},
    )
    assert client.variables["input"]["signalMetadata"]["options"][0]["value"] == "staging"
    with pytest.raises(ValueError):
        await client.create_response("session-1", "Choose", response_type="elicitation", signal="select")
    with pytest.raises(ValueError):
        await client.create_response("session-1", "stop", signal="stop")
    await client.create_response("session-1", "part one", signal="continue")
    assert client.variables["input"]["signal"] == "continue"
    await client.create_response("session-1", "done")
    assert "signal" not in client.variables["input"]
