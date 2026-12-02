"""Plugin-local registry of connected Linear Agent adapters, one per Hermes profile.

A standalone plugin is loaded under one package identity per installation
mode, so it can keep runtime state locally instead of mutating Hermes' global
tool registry.

Hermes' multiplexing gateway runs every profile in one process, so several
profiles can each have a connected adapter with its own Linear app token,
``mutation_policy`` and app user. Adapters are therefore keyed by the profile
home they were built for, and tools resolve the adapter for the profile whose
turn they run in (Hermes binds that profile's home around every routed turn).
A single process-wide slot would let the last profile to connect serve every
profile's tool calls, and one profile's disconnect would strand the others.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from hermes_constants import get_hermes_home, hermes_home_key

if TYPE_CHECKING:
    from .adapter import LinearAgentAdapter

_lock = threading.Lock()
_adapters: dict[str, LinearAgentAdapter] = {}


def current_profile_key() -> str:
    """Registry key for the Hermes profile the current task runs under."""
    return hermes_home_key(get_hermes_home())


def _key_for(adapter: LinearAgentAdapter) -> str:
    # An adapter records its profile at construction; fall back to the current
    # profile for one built without ``__init__`` (test doubles).
    return getattr(adapter, "profile_key", None) or current_profile_key()


def register_adapter(adapter: LinearAgentAdapter) -> None:
    """Make ``adapter`` the connected adapter for the profile it was built for."""
    with _lock:
        _adapters[_key_for(adapter)] = adapter


def unregister_adapter(adapter: LinearAgentAdapter) -> None:
    """Forget ``adapter`` unless its profile has since connected a newer one."""
    key = _key_for(adapter)
    with _lock:
        if _adapters.get(key) is adapter:
            del _adapters[key]


def get_active_adapter() -> LinearAgentAdapter:
    """Return the connected adapter for the current profile.

    Fails closed: another profile's adapter is never returned, so a tool call
    can't borrow a different profile's Linear credentials or mutation policy.
    """
    key = current_profile_key()
    with _lock:
        adapter = _adapters.get(key)
    if adapter is None:
        raise RuntimeError(
            "linear_agent platform is not currently connected for this Hermes profile. "
            "Make sure the Linear Agent plugin is enabled for it and the gateway is running."
        )
    return adapter


def clear_adapters() -> None:
    """Forget every registered adapter (tests)."""
    with _lock:
        _adapters.clear()


def set_active_adapter(adapter: LinearAgentAdapter | None) -> None:
    """Register ``adapter`` for its profile, or clear the current profile's slot when ``None``.

    Kept for callers of the previous single-slot API.
    """
    if adapter is not None:
        register_adapter(adapter)
        return
    key = current_profile_key()
    with _lock:
        _adapters.pop(key, None)
