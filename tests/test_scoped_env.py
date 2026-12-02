"""Profile-scoped settings under Hermes' multiplexing gateway.

One gateway process serves several profiles; a secondary profile's ``.env`` is
never loaded into ``os.environ`` and is only reachable through
``agent.secret_scope`` while that profile's scope is installed. These tests pin
the behavior that broke when the plugin read ``os.environ`` directly: a
secondary profile's adapter saw the launch profile's environment, so it was
never env-enabled, failed config validation, and rejected every webhook as
"Webhook secret not configured".

Secondary-profile tests bind the profile's home as well as its secrets, as
Hermes' own profile scope does, so profile-relative paths (the cached OAuth
token) resolve to that profile too.
"""

from __future__ import annotations

from contextlib import ExitStack, contextmanager

import pytest
from agent.secret_scope import reset_multiplex_context, reset_secret_scope, set_multiplex_context, set_secret_scope
from gateway.config import PlatformConfig
from hermes_constants import reset_hermes_home_override, set_hermes_home_override

from hermes_linear_agent.adapter import LinearAgentAdapter, _env_enablement, validate_config
from hermes_linear_agent.env import scoped_env
from hermes_linear_agent.oauth import persist_auth_token

SECONDARY_SECRETS = {
    "LINEAR_AGENT_WEBHOOK_SECRET": "secondary-webhook-secret",
    "LINEAR_AGENT_CLIENT_ID": "secondary-client-id",
    "LINEAR_AGENT_CLIENT_SECRET": "secondary-client-secret",
    "LINEAR_AGENT_WORKSPACE_ID": "secondary-workspace",
    "LINEAR_AGENT_ALLOWED_USERS": "user-a,user-b",
}


@contextmanager
def _multiplexed(secrets=None, *, home=None):
    """Run under multiplex semantics, optionally bound to a profile's home and secret scope."""
    with ExitStack() as stack:
        mux = set_multiplex_context(True)
        stack.callback(reset_multiplex_context, mux)
        if home is not None:
            home_token = set_hermes_home_override(str(home))
            stack.callback(reset_hermes_home_override, home_token)
        if secrets is not None:
            scope = set_secret_scope(secrets, profile_home=str(home) if home is not None else None)
            stack.callback(reset_secret_scope, scope)
        yield


@pytest.fixture
def homes(monkeypatch, tmp_path):
    """Launch (default) and secondary profile homes; the launch env must stay invisible to the secondary."""
    launch, secondary = tmp_path / "launch", tmp_path / "secondary"
    launch.mkdir()
    secondary.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(launch))
    for name in SECONDARY_SECRETS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("LINEAR_AGENT_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("LINEAR_AGENT_AUTH_PATH", raising=False)
    monkeypatch.setenv("LINEAR_AGENT_WEBHOOK_SECRET", "launch-webhook-secret")
    return launch, secondary


def test_scoped_env_reads_the_active_profile_scope_not_os_environ(homes):
    _launch, secondary = homes
    with _multiplexed(SECONDARY_SECRETS, home=secondary):
        assert scoped_env("LINEAR_AGENT_WEBHOOK_SECRET") == "secondary-webhook-secret"


def test_scoped_env_never_borrows_another_profiles_value_on_a_scope_miss(homes):
    _launch, secondary = homes
    with _multiplexed({"LINEAR_AGENT_CLIENT_ID": "x"}, home=secondary):
        assert scoped_env("LINEAR_AGENT_WEBHOOK_SECRET") == ""


def test_scoped_env_unscoped_launch_profile_reads_its_own_environment(homes):
    # The launch profile constructs and sends unscoped; its os.environ is its own.
    with _multiplexed():
        assert scoped_env("LINEAR_AGENT_WEBHOOK_SECRET") == "launch-webhook-secret"


def test_scoped_env_unscoped_secondary_profile_gets_nothing_from_os_environ(homes):
    # A task bound to another profile's home whose secret scope went missing
    # must not fall back to the launch profile's credentials.
    _launch, secondary = homes
    with _multiplexed(home=secondary):
        assert scoped_env("LINEAR_AGENT_WEBHOOK_SECRET") == ""


def test_scoped_env_without_multiplexing_reads_os_environ(homes):
    assert scoped_env("LINEAR_AGENT_WEBHOOK_SECRET") == "launch-webhook-secret"
    assert scoped_env("LINEAR_AGENT_CLIENT_ID") == ""


def test_secondary_profile_is_env_enabled_and_validates_from_its_scope(homes):
    _launch, secondary = homes
    with _multiplexed(SECONDARY_SECRETS, home=secondary):
        seed = _env_enablement()
        assert seed is not None
        assert seed["webhook_secret"] == "secondary-webhook-secret"
        assert seed["client_id"] == "secondary-client-id"
        # Client credentials alone must validate (tokens are minted at runtime).
        assert validate_config(PlatformConfig(enabled=True, extra={})) is True


def test_secondary_profile_adapter_reads_its_own_settings_and_token(homes):
    launch, secondary = homes
    launch_state = launch / "plugin-state" / "linear-agent" / "oauth.json"
    persist_auth_token(launch_state, {"access_token": "launch-cached-token"})
    with _multiplexed(SECONDARY_SECRETS, home=secondary):
        adapter = LinearAgentAdapter(PlatformConfig(enabled=True, extra={}))
        seed = _env_enablement()
    assert adapter._webhook_secret == "secondary-webhook-secret"
    assert adapter._workspace_id == "secondary-workspace"
    assert adapter._allowed_users == ["user-a", "user-b"]
    assert adapter._access_token != "launch-cached-token"
    assert "access_token" not in (seed or {})


def test_platform_extra_wins_over_the_profile_scope(homes):
    _launch, secondary = homes
    with _multiplexed(SECONDARY_SECRETS, home=secondary):
        adapter = LinearAgentAdapter(PlatformConfig(enabled=True, extra={"webhook_secret": "extra-secret"}))
    assert adapter._webhook_secret == "extra-secret"
