"""Per-profile adapter registry under Hermes' multiplexing gateway."""

from __future__ import annotations

from contextlib import contextmanager

import pytest
from hermes_constants import reset_hermes_home_override, set_hermes_home_override

from hermes_linear_agent import registry


class _Adapter:
    def __init__(self, name: str) -> None:
        self.name = name
        self.profile_key = registry.current_profile_key()


@contextmanager
def _profile(home):
    token = set_hermes_home_override(str(home))
    try:
        yield
    finally:
        reset_hermes_home_override(token)


@pytest.fixture
def homes(monkeypatch, tmp_path):
    launch, other = tmp_path / "launch", tmp_path / "other"
    launch.mkdir()
    other.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(launch))
    registry.clear_adapters()
    yield launch, other
    registry.clear_adapters()


def test_each_profile_resolves_its_own_adapter(homes):
    launch, other = homes
    with _profile(launch):
        launch_adapter = _Adapter("launch")
        registry.register_adapter(launch_adapter)
    with _profile(other):
        other_adapter = _Adapter("other")
        registry.register_adapter(other_adapter)

    with _profile(launch):
        assert registry.get_active_adapter() is launch_adapter
    with _profile(other):
        assert registry.get_active_adapter() is other_adapter


def test_a_profile_without_an_adapter_never_borrows_another(homes):
    launch, other = homes
    with _profile(other):
        registry.register_adapter(_Adapter("other"))
    with _profile(launch), pytest.raises(RuntimeError, match="not currently connected"):
        registry.get_active_adapter()


def test_disconnecting_one_profile_keeps_the_others_connected(homes):
    launch, other = homes
    with _profile(launch):
        launch_adapter = _Adapter("launch")
        registry.register_adapter(launch_adapter)
    with _profile(other):
        other_adapter = _Adapter("other")
        registry.register_adapter(other_adapter)
        registry.unregister_adapter(other_adapter)

    with _profile(launch):
        assert registry.get_active_adapter() is launch_adapter
    with _profile(other), pytest.raises(RuntimeError):
        registry.get_active_adapter()


def test_a_stale_adapter_cannot_unregister_its_replacement(homes):
    launch, _other = homes
    with _profile(launch):
        old, new = _Adapter("old"), _Adapter("new")
        registry.register_adapter(old)
        registry.register_adapter(new)
        registry.unregister_adapter(old)
        assert registry.get_active_adapter() is new


def test_a_routed_turn_resolves_the_adapter_that_received_its_session(homes, monkeypatch):
    # gateway.profile_routes can run a Linear session under a profile that has
    # no Linear adapter of its own; tools must use the receiving adapter.
    launch, other = homes
    with _profile(launch):
        receiver = _Adapter("receiver")
        registry.register_adapter(receiver)
        registry.bind_session("agent-session-1", receiver)
    monkeypatch.setenv("HERMES_SESSION_PLATFORM", "linear_agent")
    monkeypatch.setenv("HERMES_SESSION_CHAT_ID", "agent-session-1")
    with _profile(other):
        assert registry.get_active_adapter() is receiver


def test_an_unknown_session_never_borrows_another_profiles_adapter(homes, monkeypatch):
    launch, other = homes
    with _profile(launch):
        registry.register_adapter(_Adapter("launch"))
    monkeypatch.setenv("HERMES_SESSION_PLATFORM", "linear_agent")
    monkeypatch.setenv("HERMES_SESSION_CHAT_ID", "unknown-session")
    with _profile(other), pytest.raises(RuntimeError):
        registry.get_active_adapter()


def test_session_bindings_are_dropped_with_their_adapter(homes, monkeypatch):
    launch, other = homes
    with _profile(launch):
        receiver = _Adapter("receiver")
        registry.register_adapter(receiver)
        registry.bind_session("agent-session-1", receiver)
        registry.unregister_adapter(receiver)
    monkeypatch.setenv("HERMES_SESSION_PLATFORM", "linear_agent")
    monkeypatch.setenv("HERMES_SESSION_CHAT_ID", "agent-session-1")
    with _profile(other), pytest.raises(RuntimeError):
        registry.get_active_adapter()
