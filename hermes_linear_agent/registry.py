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

Hermes can also route a Linear session to a profile other than the one whose
adapter received it (``gateway.profile_routes``). Each dispatched session is
therefore bound to its receiving adapter, and a tool running in a Linear
session's turn resolves that adapter first, whatever profile the turn runs as.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from typing import TYPE_CHECKING

from hermes_constants import get_hermes_home, hermes_home_key

if TYPE_CHECKING:
    from .adapter import LinearAgentAdapter

try:  # Published plugin API: the routed turn's session variables.
    from gateway.session_context import get_session_env
except ImportError:  # pragma: no cover - older Hermes without session context
    get_session_env = None  # type: ignore[assignment]

PLATFORM = "linear_agent"
_MAX_SESSIONS = 1024

_lock = threading.Lock()
_adapters: dict[str, LinearAgentAdapter] = {}
_sessions: OrderedDict[str, LinearAgentAdapter] = OrderedDict()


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
    """Forget ``adapter`` (and its sessions) unless its profile has since connected a newer one."""
    key = _key_for(adapter)
    with _lock:
        if _adapters.get(key) is adapter:
            del _adapters[key]
        for chat_id in [chat for chat, owner in _sessions.items() if owner is adapter]:
            del _sessions[chat_id]


def bind_session(chat_id: str, adapter: LinearAgentAdapter) -> None:
    """Record that ``adapter`` received the Linear session ``chat_id``."""
    if not chat_id:
        return
    with _lock:
        _sessions[chat_id] = adapter
        _sessions.move_to_end(chat_id)
        while len(_sessions) > _MAX_SESSIONS:
            _sessions.popitem(last=False)


def current_linear_session_id() -> str:
    """The Linear agent session this turn belongs to, or ``""`` outside a Linear turn."""
    if get_session_env is None or get_session_env("HERMES_SESSION_PLATFORM") != PLATFORM:
        return ""
    return get_session_env("HERMES_SESSION_CHAT_ID")


def _current_session_adapter() -> LinearAgentAdapter | None:
    """The adapter that received the Linear session this turn belongs to, if any."""
    chat_id = current_linear_session_id()
    with _lock:
        return _sessions.get(chat_id) if chat_id else None


def get_active_adapter() -> LinearAgentAdapter:
    """Return the adapter for the current turn: its Linear session's, else its profile's.

    Fails closed: an unrelated profile's adapter is never returned, so a tool
    call can't borrow another profile's Linear credentials or mutation policy.
    """
    session_adapter = _current_session_adapter()
    if session_adapter is not None:
        return session_adapter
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
        _sessions.clear()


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
