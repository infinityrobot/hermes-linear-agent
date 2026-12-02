"""Fail-closed writes, URL-chosen profiles, token recovery and credential precedence."""

from __future__ import annotations

import aiohttp
import pytest
from gateway.config import PlatformConfig

from hermes_linear_agent import oauth
from hermes_linear_agent.adapter import LinearAgentAdapter, _apply_yaml_config, _merge_policy
from hermes_linear_agent.client import LinearApiError, _require_policy
from hermes_linear_agent.oauth import LinearOAuthConfig, LinearOAuthError, LinearOAuthTokenManager

# --- mutation_policy fails closed --------------------------------------------


def test_policy_strings_are_coerced_not_truthy():
    policy = _merge_policy(
        {"delete_comments": "false", "create_comments": "true", "update_issues": "no", "create_issues": "yes"}
    )
    assert policy["delete_comments"] is False
    assert policy["update_issues"] is False
    assert policy["create_comments"] is True
    assert policy["create_issues"] is True


@pytest.mark.parametrize("value", [2, -1, 0, 1.0, ["x"], {"a": 1}, "enabled", None])
def test_only_true_one_or_a_truthy_string_enables_a_write(value):
    assert _merge_policy({"create_comments": value})["create_comments"] is False


@pytest.mark.parametrize("value", [True, 1, "true", "1", "YES", " on "])
def test_true_one_and_truthy_strings_enable_a_write(value):
    assert _merge_policy({"create_comments": value})["create_comments"] is True


def test_unknown_policy_keys_are_not_carried_into_the_policy():
    assert "create_comment" not in _merge_policy({"create_comment": True})


def test_require_policy_accepts_only_true():
    _require_policy({"create_comments": True}, "create_comments", "Comments")
    for value in ("false", "true", 1, "yes", None):
        with pytest.raises(LinearApiError, match="disabled by mutation_policy"):
            _require_policy({"create_comments": value}, "create_comments", "Comments")


# --- a webhook URL cannot choose the Hermes profile ----------------------------


@pytest.mark.asyncio
async def test_profile_prefixed_webhook_paths_are_not_served(monkeypatch):
    import gateway.status as status_mod

    monkeypatch.setattr(status_mod, "acquire_scoped_lock", lambda scope, identity, metadata=None: (True, None))
    monkeypatch.setattr("gateway.status_scoped_locks.release_scoped_lock", lambda scope, identity: None)
    adapter = LinearAgentAdapter(
        PlatformConfig(
            enabled=True,
            extra={"access_token": "t", "webhook_secret": "s", "webhook_host": "127.0.0.1", "webhook_port": 0},
        )
    )
    adapter._discover_app_user_id = _noop
    assert await adapter.connect() is True
    try:
        port = adapter._runner.addresses[0][1]
        async with aiohttp.ClientSession() as http:
            async with http.post(f"http://127.0.0.1:{port}/p/work/hermes/linear-agent", data=b"{}") as response:
                assert response.status == 404
    finally:
        await adapter.disconnect()


async def _noop():
    return None


def test_dispatch_source_never_carries_a_profile():
    from hermes_linear_agent.webhook import extract_context

    adapter = LinearAgentAdapter(PlatformConfig(enabled=True, extra={"access_token": "t", "webhook_secret": "s"}))
    payload = {
        "action": "prompted",
        "agentSession": {"id": "session-1", "issueId": "issue-1"},
        "agentActivity": {"id": "a-1", "userId": "user-1", "content": {"body": "hi"}},
        "organizationId": "workspace-1",
    }
    source = adapter._build_source(extract_context(payload, {}))
    assert not getattr(source, "profile", None)


# --- a revoked refresh token recovers through client credentials ----------------


@pytest.mark.asyncio
async def test_a_revoked_refresh_token_falls_back_to_client_credentials(monkeypatch):
    async def revoked(**_kwargs):
        raise LinearOAuthError("Linear OAuth token request failed: invalid_grant")

    minted = []

    async def client_credentials(**kwargs):
        minted.append(kwargs["client_id"])
        return {"access_token": "app-token", "expires_in": 3600}

    monkeypatch.setattr(oauth, "_async_refresh_token", revoked)
    monkeypatch.setattr(oauth, "_async_client_credentials_token", client_credentials)
    persisted = []
    manager = LinearOAuthTokenManager(
        LinearOAuthConfig(
            client_id="id",
            client_secret="secret",
            refresh_token="revoked",
            grant_type="refresh_token",
            persist_callback=persisted.append,
        )
    )

    assert await manager.get_access_token() == "app-token"
    assert minted == ["id"]
    assert manager.config.grant_type == "client_credentials"
    assert manager.config.refresh_token == ""
    assert "refresh_token" not in persisted[-1]


@pytest.mark.asyncio
async def test_a_revoked_refresh_token_explains_when_client_credentials_are_disabled(monkeypatch):
    async def revoked(**_kwargs):
        raise LinearOAuthError("invalid_grant")

    async def disabled(**_kwargs):
        raise LinearOAuthError("unauthorized_client: client credentials are not enabled")

    monkeypatch.setattr(oauth, "_async_refresh_token", revoked)
    monkeypatch.setattr(oauth, "_async_client_credentials_token", disabled)
    manager = LinearOAuthTokenManager(
        LinearOAuthConfig(client_id="id", client_secret="secret", refresh_token="revoked", grant_type="refresh_token")
    )

    with pytest.raises(LinearOAuthError, match="revoked or expired and the client-credentials grant failed"):
        await manager.get_access_token()


# --- one precedence for credentials: the profile's .env wins ---------------------


@pytest.mark.parametrize(
    "key, env", [("client_id", "LINEAR_AGENT_CLIENT_ID"), ("client_secret", "LINEAR_AGENT_CLIENT_SECRET")]
)
def test_profile_env_wins_over_top_level_yaml_credentials(monkeypatch, key, env):
    monkeypatch.setenv(env, "rotated")
    assert key not in (_apply_yaml_config({}, {key: "stale"}) or {})
    monkeypatch.delenv(env)
    assert (_apply_yaml_config({}, {key: "fallback"}) or {})[key] == "fallback"
