"""Team and label resolution sent to Linear's GraphQL API."""

from __future__ import annotations

import pytest

from hermes_linear_agent.client import LinearApiError, LinearGraphQLClient

TEAM_UUID = "6f0c1a2b-3c4d-4e5f-8a9b-0c1d2e3f4a5b"


class _RecordingClient(LinearGraphQLClient):
    """Answer team and workflow-state queries from fixtures, recording each request."""

    def __init__(self, teams=None):
        super().__init__("token")
        self.requests: list[tuple[str, dict]] = []
        self.teams = teams if teams is not None else [{"id": TEAM_UUID, "key": "ENG", "name": "Engineering"}]

    async def execute(self, query, variables=None):
        self.requests.append((query, variables or {}))
        if "teams(" in query:
            return {"teams": {"nodes": self.teams}}
        if "workflowStates(" in query:
            return {"workflowStates": {"nodes": [{"id": "state-done", "name": "Done", "type": "completed"}]}}
        if "issueLabels(" in query:
            return {"issueLabels": {"nodes": []}}
        raise AssertionError(f"unexpected query: {query}")

    def state_filter(self):
        return next(v for q, v in self.requests if "workflowStates(" in q)["filter"]


@pytest.mark.asyncio
@pytest.mark.parametrize("team", ["ENG", "eng", "Engineering"])
async def test_statuses_resolve_a_team_key_or_name(team):
    client = _RecordingClient()
    statuses = await client.list_issue_statuses(team_id=team)

    assert [s["name"] for s in statuses] == ["Done"]
    team_query = next(v for q, v in client.requests if "teams(" in q)["filter"]
    assert team_query == {"or": [{"key": {"eqIgnoreCase": team}}, {"name": {"eqIgnoreCase": team}}]}
    assert client.state_filter() == {"team": {"id": {"eq": TEAM_UUID}}}


@pytest.mark.asyncio
async def test_statuses_use_a_team_uuid_without_a_lookup():
    client = _RecordingClient()
    await client.list_issue_statuses(team_id=TEAM_UUID)

    assert not any("teams(" in q for q, _ in client.requests)
    assert client.state_filter() == {"team": {"id": {"eq": TEAM_UUID}}}


@pytest.mark.asyncio
async def test_get_issue_status_finds_a_state_by_team_name():
    client = _RecordingClient()
    status = await client.get_issue_status("done", team="Engineering")
    assert status and status["id"] == "state-done"


@pytest.mark.asyncio
async def test_an_exact_key_match_wins_over_a_name_match():
    other = {"id": "other-team", "key": "OPS", "name": "ENG"}
    client = _RecordingClient(teams=[other, {"id": TEAM_UUID, "key": "ENG", "name": "Engineering"}])
    await client.list_issue_statuses(team_id="ENG")
    assert client.state_filter() == {"team": {"id": {"eq": TEAM_UUID}}}


@pytest.mark.asyncio
async def test_an_unknown_team_is_reported():
    client = _RecordingClient(teams=[])
    with pytest.raises(LinearApiError, match="No team found matching 'Nope'"):
        await client.list_issue_statuses(team_id="Nope")


@pytest.mark.asyncio
async def test_label_lookup_can_include_workspace_labels():
    client = _RecordingClient()
    await client.list_issue_labels(team="ENG", include_workspace=True)
    await client.list_issue_labels(team="ENG")

    with_workspace, team_only = (v["filter"] for _, v in client.requests)
    assert with_workspace == {
        "or": [
            {"team": {"or": [{"key": {"eqIgnoreCase": "ENG"}}, {"name": {"eqIgnoreCase": "ENG"}}]}},
            {"team": {"null": True}},
        ]
    }
    assert team_only == {"team": {"or": [{"key": {"eqIgnoreCase": "ENG"}}, {"name": {"eqIgnoreCase": "ENG"}}]}}


@pytest.mark.asyncio
async def test_labels_match_a_team_name_like_statuses_do():
    """One team matcher: a team name that resolves statuses also scopes labels."""
    client = _RecordingClient()
    await client.list_issue_labels(team="engineering")
    ((_, variables),) = client.requests
    assert variables["filter"]["team"] == {
        "or": [{"key": {"eqIgnoreCase": "engineering"}}, {"name": {"eqIgnoreCase": "engineering"}}]
    }
