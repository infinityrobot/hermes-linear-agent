"""Profile-scoped settings under Hermes' multiplexing gateway.

One gateway process serves several profiles; a secondary profile's ``.env`` is
never loaded into ``os.environ`` and is only reachable through
``agent.secret_scope`` while that profile's scope is installed. These tests pin
the behavior that broke when the plugin read ``os.environ`` directly: a
secondary profile's adapter saw the launch profile's environment, so it was
never env-enabled, failed config validation, and rejected every webhook as
"Webhook secret not configured".
"""

from __future__ import annotations

from contextlib import contextmanager

import pytest
from agent.secret_scope import reset_multiplex_context, reset_secret_scope, set_multiplex_context, set_secret_scope
from gateway.config import PlatformConfig

from hermes_linear_agent.adapter import LinearAgentAdapter, _env_enablement, validate_config
from hermes_linear_agent.env import scoped_env

SECONDARY_SECRETS = {
    "LINEAR_AGENT_WEBHOOK_SECRET": "secondary-webhook-secret",
    "LINEAR_AGENT_CLIENT_ID": "secondary-client-id",
    "LINEAR_AGENT_CLIENT_SECRET": "secondary-client-secret",
    "LINEAR_AGENT_WORKSPACE_ID": "secondary-workspace",
    "LINEAR_AGENT_ALLOWED_USERS": "user-a,user-b",
}


@contextmanager
def _multiplexed(secrets=None, *, profile_home=None):
    """Run under multiplex semantics, optionally inside a profile secret scope."""
    mux = set_multiplex_context(True)
    scope = set_secret_scope(secrets, profile_home=profile_home) if secrets is not None else None
    try:
        yield
    finally:
        if scope is not None:
            reset_secret_scope(scope)
        reset_multiplex_context(mux)


@pytest.fixture
def launch_env(monkeypatch, tmp_path):
    """The launch (default) profile's process environment, which a secondary must not see."""
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "launch"))
    for name in SECONDARY_SECRETS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("LINEAR_AGENT_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("LINEAR_AGENT_WEBHOOK_SECRET", "launch-webhook-secret")
    return tmp_path


def test_scoped_env_reads_the_active_profile_scope_not_os_environ(launch_env):
    with _multiplexed(SECONDARY_SECRETS, profile_home=str(launch_env / "secondary")):
        assert scoped_env("LINEAR_AGENT_WEBHOOK_SECRET") == "secondary-webhook-secret"


def test_scoped_env_never_borrows_another_profiles_value_on_a_scope_miss(launch_env):
    with _multiplexed({"LINEAR_AGENT_CLIENT_ID": "x"}, profile_home=str(launch_env / "secondary")):
        assert scoped_env("LINEAR_AGENT_WEBHOOK_SECRET") == ""


def test_scoped_env_unscoped_under_multiplexing_is_the_launch_profile(launch_env):
    # The default profile constructs and sends unscoped; its os.environ is its own.
    with _multiplexed():
        assert scoped_env("LINEAR_AGENT_WEBHOOK_SECRET") == "launch-webhook-secret"


def test_scoped_env_without_multiplexing_reads_os_environ(launch_env):
    assert scoped_env("LINEAR_AGENT_WEBHOOK_SECRET") == "launch-webhook-secret"
    assert scoped_env("LINEAR_AGENT_CLIENT_ID") == ""


def test_secondary_profile_is_env_enabled_and_validates_from_its_scope(launch_env):
    with _multiplexed(SECONDARY_SECRETS, profile_home=str(launch_env / "secondary")):
        seed = _env_enablement()
        assert seed is not None
        assert seed["webhook_secret"] == "secondary-webhook-secret"
        assert seed["client_id"] == "secondary-client-id"
        # Client credentials alone must validate (tokens are minted at runtime).
        assert validate_config(PlatformConfig(enabled=True, extra={})) is True


def test_secondary_profile_adapter_reads_its_own_settings(launch_env):
    with _multiplexed(SECONDARY_SECRETS, profile_home=str(launch_env / "secondary")):
        adapter = LinearAgentAdapter(PlatformConfig(enabled=True, extra={}))
    assert adapter._webhook_secret == "secondary-webhook-secret"
    assert adapter._workspace_id == "secondary-workspace"
    assert adapter._allowed_users == ["user-a", "user-b"]


def test_yaml_still_wins_over_the_profile_scope(launch_env):
    with _multiplexed(SECONDARY_SECRETS, profile_home=str(launch_env / "secondary")):
        adapter = LinearAgentAdapter(PlatformConfig(enabled=True, extra={"webhook_secret": "yaml-secret"}))
    assert adapter._webhook_secret == "yaml-secret"
