"""Receipt, retry and fast HTTP acceptance without touching production."""

import asyncio
import hashlib
import hmac
import json
import sqlite3
import time
from typing import cast

import pytest
from gateway.config import PlatformConfig

from hermes_linear_agent.adapter import LinearAgentAdapter
from hermes_linear_agent.client import LinearGraphQLClient
from hermes_linear_agent.delivery_journal import DeliveryJournal


def signed(payload):
    payload = {**payload, "webhookTimestamp": int(time.time() * 1000)}
    raw = json.dumps(payload).encode()
    sig = hmac.new(b"test-secret", raw, hashlib.sha256).hexdigest()
    return raw, {"Linear-Signature": sig, "Linear-Delivery": "receipt-1"}


class SlowClient:
    async def get_comment_thread_root_id(self, comment_id):
        await asyncio.sleep(0.12)
        return "root-1"


@pytest.mark.asyncio
async def test_deferred_delivery_is_durable_before_reply_and_resolves_source_off_path(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    adapter = LinearAgentAdapter(
        PlatformConfig(
            enabled=True,
            extra={
                "access_token": "placeholder",
                "webhook_secret": "test-secret",
                "allow_all_users": True,
                "ack_on_created": False,
                "auto_start_on_delegation": False,
                "reply_in_source_thread": True,
                "mutation_policy": {"create_comments": True},
            },
        ),
        client=cast(LinearGraphQLClient, SlowClient()),
    )
    delivered = asyncio.Event()

    async def handler(event):
        delivered.set()

    adapter.handle_message = handler
    raw, headers = signed(
        {
            "action": "prompted",
            "agentSession": {"id": "session-1", "issueId": "issue-1"},
            "agentActivity": {"id": "activity-1", "userId": "user-1", "content": {"body": "Please check"}},
            "sourceCommentId": "source-1",
            "organizationId": "workspace-1",
        }
    )
    start = time.monotonic()
    reply, status = await adapter.handle_webhook(headers, raw, deferred=True)
    assert status == 200 and reply["status"] == "accepted"
    assert time.monotonic() - start < 0.1
    duplicate, status = await adapter.handle_webhook(headers, raw, deferred=True)
    assert status == 200 and duplicate["status"] == "duplicate"
    await asyncio.wait_for(delivered.wait(), 2)
    assert adapter._source_thread_routes["session-1"] == ("issue-1", "root-1")
    path = tmp_path / "plugin-state/linear-agent/deliveries.sqlite3"
    assert path.exists()
    assert (path.stat().st_mode & 0o777) == 0o600


def test_receipts_survive_restart_but_ambiguous_work_is_quarantined(tmp_path):
    first = DeliveryJournal(tmp_path / "journal.sqlite3")
    assert first.accept("work:1", b"{}", {"Authorization": "never persist this", "Linear-Signature": "sig"}, None)
    second = DeliveryJournal(tmp_path / "journal.sqlite3")
    pending = second.pending()
    assert len(pending) == 1
    assert pending[0][2] == {"Linear-Signature": "sig"}
    assert second.claim("work:1")
    assert len(second.pending()) == 1  # preparation has not reached a write boundary
    second.begin_effects("work:1")
    assert second.pending() == []  # an ambiguous external write must not replay
    assert not second.accept("work:1", b"{}", {}, None)
    with pytest.raises(ValueError):
        second.accept("work:1", b"different", {}, None)
    second.complete("work:1")
    assert not DeliveryJournal(tmp_path / "journal.sqlite3").accept("work:1", b"{}", {}, None)


@pytest.mark.asyncio
async def test_failed_dispatch_does_not_mark_accepted_delivery_complete(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    adapter = LinearAgentAdapter(
        PlatformConfig(enabled=True, extra={"webhook_secret": "test-secret"}),
        client=cast(LinearGraphQLClient, SlowClient()),
    )
    journal = adapter._get_delivery_journal()
    assert journal.accept("work:failure", b"{}", {}, None)

    async def failed_dispatch(*args, **kwargs):
        journal.begin_effects("work:failure")
        return {"status": "error"}, 200

    adapter.handle_webhook = failed_dispatch
    await adapter._run_deferred_delivery("work:failure", {}, b"{}", None)
    with sqlite3.connect(journal.path) as db:
        assert db.execute("SELECT state FROM deliveries WHERE id='work:failure'").fetchone() == ("working",)


def test_receipts_keep_every_header_the_verifier_reads(tmp_path):
    journal = DeliveryJournal(tmp_path / "journal.sqlite3")
    headers = {
        "X-Linear-Signature": "sig",
        "X-Linear-Timestamp": "1700000000000",
        "X-Linear-Delivery": "d2",
        "Authorization": "never persist this",
    }
    assert journal.accept("alias:1", b"{}", headers, None)
    ((_identity, _body, stored, _profile),) = journal.pending()
    assert stored == {"X-Linear-Signature": "sig", "X-Linear-Timestamp": "1700000000000", "X-Linear-Delivery": "d2"}


def _replay_adapter(tmp_path, monkeypatch, dispatched):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    adapter = LinearAgentAdapter(
        PlatformConfig(
            enabled=True,
            extra={
                "access_token": "placeholder",
                "webhook_secret": "test-secret",
                "allow_all_users": True,
                "ack_on_created": False,
                "auto_start_on_delegation": False,
            },
        ),
        client=cast(LinearGraphQLClient, SlowClient()),
    )

    async def handler(event):
        dispatched.append(event)

    adapter.handle_message = handler
    return adapter


_PROMPT = {
    "action": "prompted",
    "agentSession": {"id": "session-1", "issueId": "issue-1"},
    "agentActivity": {"id": "activity-1", "userId": "user-1", "content": {"body": "Please check"}},
    "organizationId": "workspace-1",
}


@pytest.mark.asyncio
async def test_a_receipt_replayed_after_the_freshness_window_still_verifies(tmp_path, monkeypatch):
    dispatched = []
    adapter = _replay_adapter(tmp_path, monkeypatch, dispatched)
    raw, headers = signed(_PROMPT)
    accepted_at_ms = int(time.time() * 1000)
    headers["Linear-Timestamp"] = str(accepted_at_ms)
    journal = adapter._get_delivery_journal()
    assert journal.accept("late:1", raw, headers, None)

    # The gateway restarts ten minutes later and replays the receipt.
    real_time = time.time
    monkeypatch.setattr(time, "time", lambda: real_time() + 600)
    await adapter._run_deferred_delivery("late:1", headers, raw, None)

    assert len(dispatched) == 1
    assert journal.pending() == []


@pytest.mark.asyncio
async def test_a_receipt_refused_on_replay_is_finalized_not_retried(tmp_path, monkeypatch):
    dispatched = []
    adapter = _replay_adapter(tmp_path, monkeypatch, dispatched)
    raw, headers = signed(_PROMPT)
    headers["Linear-Signature"] = "0" * 64  # no longer verifies (for example a rotated secret)
    journal = adapter._get_delivery_journal()
    assert journal.accept("bad:1", raw, headers, None)

    await adapter._run_deferred_delivery("bad:1", headers, raw, None)

    assert dispatched == []
    assert journal.pending() == []
    with sqlite3.connect(journal.path) as db:
        assert db.execute("SELECT state FROM deliveries WHERE id='bad:1'").fetchone() == ("rejected",)


def _state(journal, identity):
    with sqlite3.connect(journal.path) as db:
        return db.execute("SELECT state FROM deliveries WHERE id=?", (identity,)).fetchone()[0]


@pytest.mark.asyncio
async def test_a_receipt_ignored_on_replay_is_finalized(tmp_path, monkeypatch):
    dispatched = []
    adapter = _replay_adapter(tmp_path, monkeypatch, dispatched)
    adapter._allow_all_users = False  # the allowlist was tightened before the restart
    raw, headers = signed(_PROMPT)
    journal = adapter._get_delivery_journal()
    assert journal.accept("ignored:1", raw, headers, None)

    await adapter._run_deferred_delivery("ignored:1", headers, raw, None)

    assert dispatched == []
    assert journal.pending() == []
    assert _state(journal, "ignored:1") == "done"


@pytest.mark.asyncio
async def test_a_receipt_is_kept_when_the_webhook_secret_is_missing_at_restart(tmp_path, monkeypatch):
    dispatched = []
    adapter = _replay_adapter(tmp_path, monkeypatch, dispatched)
    raw, headers = signed(_PROMPT)
    journal = adapter._get_delivery_journal()
    assert journal.accept("config:1", raw, headers, None)
    adapter._webhook_secret = ""  # the profile restarted without its secret

    await adapter._run_deferred_delivery("config:1", headers, raw, None)

    assert dispatched == []
    assert _state(journal, "config:1") == "preparing"
    assert [identity for identity, _body, _headers, _profile in journal.pending()] == ["config:1"]
