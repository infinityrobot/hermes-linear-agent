"""Profile-scoped reads of ``LINEAR_AGENT_*`` settings.

Hermes' multiplexing gateway serves several profiles from one process. A
secondary profile's ``.env`` is never loaded into ``os.environ`` (that would
leak one profile's credentials into another's turns); it is only visible
through ``agent.secret_scope.get_secret`` while that profile's secret scope is
installed — which Hermes does around adapter construction, connect, and each
routed turn. Reading ``os.environ`` directly therefore sees the *launch*
(default) profile's environment, so a secondary profile's adapter would find
no webhook secret, no client credentials and no allowlist.

``scoped_env`` resolves through the public secret-scope API first and falls
back to ``os.environ`` when no scope applies: single-profile gateways, the
default profile under multiplexing (whose ``os.environ`` *is* its own), the
standalone OAuth CLI, out-of-process cron, and Hermes builds that predate
``agent.secret_scope``. Behavior outside multiplexing is unchanged.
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
            # Multiplexing with no scope installed: this is the launch profile
            # constructing or sending unscoped, so os.environ is its own value.
            value = os.getenv(name)
    else:
        value = os.getenv(name)
    return str(value or "").strip()
