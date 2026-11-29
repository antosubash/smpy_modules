"""Review round 3: "inside a delivery" is the framework's per-context flag
(``simple_module_core.eventing.durable_events.in_delivery``), not the transport's global
lock."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from background_tasks.core.settings import BackgroundTasksSettings
from background_tasks.models import Base as BackgroundBase
from background_tasks.outbox.transport import OutboxTransport
from simple_module_core.eventing.durable_events import in_delivery
from simple_module_db import finalize_session
from sm_images.contracts import ImageProcessed
from sm_images.core.tenancy import DEFAULT_TENANT

from tests.pipeline.test_pipeline_review_fixes2 import _bounded
from tests.support.pipeline import Scripted, use_steps

T = DEFAULT_TENANT


async def _transport(pipe) -> OutboxTransport:
    async with pipe.db_state.engine.begin() as conn:
        await conn.run_sync(BackgroundBase.metadata.create_all)
    settings = BackgroundTasksSettings(
        task_always_eager=True, outbox_lease_seconds=30, outbox_handler_timeout_seconds=5
    )
    transport = OutboxTransport(
        services=SimpleNamespace(settings=settings), bus=pipe.bus, db_state=pipe.db_state
    )
    pipe.bus.durable_transport = transport
    return transport


async def test_a_durable_handler_sees_itself_inside_a_delivery(pipe):
    transport = await _transport(pipe)
    seen: list[bool] = []

    async def handler(event, ctx):
        seen.append(in_delivery())

    pipe.bus.subscribe_durable(ImageProcessed, handler, name="test.where_am_i")
    coll = await pipe.collection({})
    img = await pipe.image(coll)
    await _bounded(transport, pipe.run(img))
    assert seen == [True] and in_delivery() is False


async def test_submit_waits_for_its_own_delivery_behind_an_unrelated_one(pipe):
    """An unrelated delivery holds the dispatcher lock; an independent eager
    submit must still return only once its own durable delivery is done."""
    transport = await _transport(pipe)
    # The held delivery must outlast every bounded wait below, or its handler
    # timeout would release the lock and the contention would vanish.
    transport._services.settings.outbox_handler_timeout_seconds = 60
    use_steps(Scripted("acme.x"))
    coll = await pipe.collection({"acme.x": {}})
    other = await pipe.image(coll)
    mine = await pipe.image(coll)
    started = asyncio.Event()
    gate = asyncio.Event()
    delivered: list[str] = []

    async def handler(event, ctx):
        if event.image_id == str(other):
            started.set()
            await gate.wait()  # the unrelated delivery, in flight
        delivered.append(event.image_id)

    pipe.bus.subscribe_durable(ImageProcessed, handler, name="test.unrelated")
    async with pipe.db_state.session_factory() as s:
        await pipe.bus.publish_durable(ImageProcessed(T, str(coll.id), str(other), 0), s)
        await finalize_session(s)
    # The delivery is a task started after commit that claims its row first;
    # wait for its handler rather than a fixed sleep (#285).
    await asyncio.wait_for(started.wait(), timeout=10)
    assert transport._dispatch_lock.locked()  # the unrelated delivery holds it

    # Release the unrelated delivery only once submit's own delivery is queued
    # behind it, so the test always exercises the contention it describes.
    queued = asyncio.Event()
    dispatch = transport._dispatch

    async def dispatch_and_signal(ids):
        queued.set()
        return await dispatch(ids)

    transport._dispatch = dispatch_and_signal
    submit = asyncio.ensure_future(pipe.run(mine))
    await asyncio.wait_for(queued.wait(), timeout=10)
    assert not submit.done()  # it waits for its own delivery
    assert transport._dispatch_lock.locked() and str(other) not in delivered
    gate.set()
    done, _ = await asyncio.wait({submit}, timeout=10)
    returned_with = list(delivered)  # what was delivered when submit returned
    await _bounded(transport, asyncio.sleep(0))  # cleanup; fails on a hang
    assert done and submit.result() is None
    assert str(mine) in returned_with
