"""Profile-scoped reads of ``LINEAR_AGENT_*`` settings.

Hermes' multiplexing gateway serves several profiles from one process. A
secondary profile's ``.env`` is never loaded into ``os.environ`` (that would
leak one profile's credentials into another's turns); it is only visible
through ``agent.secret_scope.get_secret`` while that profile's secret scope is
installed — which Hermes does around adapter construction, connect, and each
routed turn. Reading ``os.environ`` directly therefore sees the *launch*
(default) profile's environment, so a secondary profile's adapter would find
no webhook secret, no client credentials and no allowlist.

``scoped_env`` resolves through the public secret-scope API first. When no
scope applies it falls back to ``os.environ``: single-profile gateways, the
standalone OAuth CLI, out-of-process cron, Hermes builds that predate
``agent.secret_scope``, and the launch (default) profile under multiplexing,
whose ``os.environ`` *is* its own. Hermes raises ``UnscopedSecretError`` on
purpose so an unscoped read can't borrow another profile's credentials, so the
fallback is refused when the task is bound to a different profile's home:
that is a scope that went missing, and it resolves to empty instead.
Behavior outside multiplexing is unchanged.

Hermes has a similar helper in ``gateway.platforms._shared``; it is not used
because this repository imports no underscore-prefixed Hermes modules
(AGENTS.md), and it would not refuse the launch-env fallback for a task bound
to another profile.
"""

from __future__ import annotations

import os

try:  # Public Hermes plugin API (developer-guide/plugins/public-api.md).
    from agent.secret_scope import UnscopedSecretError, get_secret
except ImportError:  # pragma: no cover - older Hermes without secret scopes
    UnscopedSecretError = None  # type: ignore[assignment,misc]
    get_secret = None  # type: ignore[assignment]


def scoped_env(name: str) -> str:
    """Return the stripped value of ``name`` for the active Hermes profile, or ``""``."""
    if get_secret is not None:
        try:
            value = get_secret(name)
        except UnscopedSecretError:  # type: ignore[misc]
            # Multiplexing with no secret scope installed. os.environ belongs to
            # the launch profile, so only that profile may read it.
            value = os.getenv(name) if _serving_launch_profile() else None
    else:
        value = os.getenv(name)
    return str(value or "").strip()


def _serving_launch_profile() -> bool:
    """True unless the current task is bound to a profile home other than the launch home."""
    try:
        from hermes_constants import get_hermes_home_override, get_routing_process_hermes_home, hermes_home_key
    except ImportError:  # pragma: no cover - older Hermes without home overrides
        return True
    override = get_hermes_home_override()
    return override is None or hermes_home_key(override) == hermes_home_key(get_routing_process_hermes_home())
