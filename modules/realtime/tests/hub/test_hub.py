import json

import pytest
from sm_realtime.hub import RealtimeHub, RealtimeMessage, topic

CHANNEL = "test.resource"


def message(tenant="a", key="42", exclude=None):
    return RealtimeMessage(CHANNEL, key, "updated", ("resource",), tenant, exclude, "origin", "id")


def subscribe(hub, user="user", tenant="a", key="42"):
    return hub.open_stream(user, tenant, "127.0.0.1", {topic(tenant, CHANNEL, key)})


@pytest.mark.asyncio
async def test_local_fanout_by_topic():
    hub = RealtimeHub()
    first = subscribe(hub)
    second = subscribe(hub)
    unrelated = subscribe(hub, key="43")
    msg = message()
    await hub.publish(msg)
    assert first.queue.get_nowait() == second.queue.get_nowait() == msg
    assert unrelated.queue.empty()
    hub.close_stream(first)
    assert hub.count(user="user", tenant="a", ip="127.0.0.1") == 2
    assert hub.stats() == {"streams": 2, "by_channel": {CHANNEL: 2}}


@pytest.mark.asyncio
async def test_tenant_isolation():
    hub = RealtimeHub()
    a = subscribe(hub, tenant="a")
    b = subscribe(hub, tenant="b")
    for tenant, recipient, other in [("a", a, b), ("b", b, a)]:
        msg = message(tenant)
        await hub.publish(msg)
        assert recipient.queue.get_nowait() == msg
        assert other.queue.empty()


def test_exclude_skips_origin_stream():
    hub = RealtimeHub()
    origin = subscribe(hub)
    other = subscribe(hub)
    msg = message(exclude=origin.id)
    hub.deliver_local(msg)
    assert origin.queue.empty()
    assert other.queue.get_nowait() == msg


def test_unkeyed_subscription_gets_all_keys_and_keyed_subscription_gets_its_key():
    hub = RealtimeHub()
    wildcard = subscribe(hub, key=None)
    keyed = subscribe(hub)
    both = hub.open_stream(
        "user", "a", "127.0.0.1", {topic("a", CHANNEL, key) for key in (None, "42")}
    )
    for key in (None, "43", "42"):
        msg = message(key=key)
        hub.deliver_local(msg)
        assert wildcard.queue.get_nowait() == both.queue.get_nowait() == msg
        assert both.queue.empty()
        if key == "42":
            assert keyed.queue.get_nowait() == msg
        else:
            assert keyed.queue.empty()


@pytest.mark.asyncio
async def test_overflow_enqueues_single_resync():
    hub = RealtimeHub()
    stream = subscribe(hub)
    msg = message()
    for _ in range(64):
        await hub.publish(msg)
    assert stream.queue.qsize() == 64
    await hub.publish(msg)
    await hub.publish(msg)
    assert stream.queue.get_nowait() == ("resync",)
    assert stream.queue.empty()
    await hub.publish(msg)
    assert stream.queue.get_nowait() == msg


def test_revoke_user_enqueues_bye_and_marks_closed():
    hub = RealtimeHub(queue_size=1)
    target = subscribe(hub, user="target")
    other = subscribe(hub, user="other")
    hub.deliver_local(message())
    hub.revoke("target", "revoked")
    hub.deliver_local(message())
    assert target.closed_reason == "revoked"
    assert target.queue.get_nowait() == ("bye", "revoked")
    assert target.queue.empty()
    assert other.closed_reason is None


def test_revoke_all():
    hub = RealtimeHub()
    streams = [subscribe(hub, user=user) for user in ("first", "second")]
    hub.revoke(None, "revoked")
    for stream in streams:
        assert stream.closed_reason == "revoked"
        assert stream.queue.get_nowait() == ("bye", "revoked")


@pytest.mark.asyncio
async def test_shutdown_sets_closing():
    hub = RealtimeHub()
    stream = subscribe(hub)
    assert not hub.closing.is_set()
    await hub.shutdown()
    assert hub.closing.is_set()
    assert stream.queue.get_nowait() == ("bye", "shutdown")


def test_wire_roundtrip():
    msg = message()
    wire = msg.to_wire()
    assert json.loads(wire) == {
        "v": 1,
        "id": "id",
        "tenant": "a",
        "channel": CHANNEL,
        "key": "42",
        "event": "updated",
        "only": ["resource"],
        "exclude": None,
        "origin": "origin",
    }
    assert RealtimeMessage.from_wire(wire) == msg
    data = json.loads(wire)
    with pytest.raises(ValueError):
        RealtimeMessage.from_wire(json.dumps({**data, "v": 2}))


def test_stats_scoped_to_tenant():
    hub = RealtimeHub()
    hub.open_stream("u1", "tenant-a", "ip", {"tenant-a/secret.channel/"})
    hub.open_stream("u2", "tenant-b", "ip", {"tenant-b/other/"})

    assert hub.stats("tenant-a") == {"streams": 1, "by_channel": {"secret.channel": 1}}
    assert hub.stats("tenant-b") == {"streams": 1, "by_channel": {"other": 1}}
    assert hub.stats()["streams"] == 2
