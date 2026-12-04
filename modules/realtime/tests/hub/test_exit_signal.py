import asyncio
import signal

from sm_realtime.hub.exit_signal import install_exit_hook
from sm_realtime.hub.hub import RealtimeHub


class FakeSignals:
    def __init__(self, initial):
        self.handlers = dict(initial)
        self.raised = []

    def getsignal(self, sig):
        return self.handlers.get(sig)

    def setsignal(self, sig, handler):
        if handler is None:
            raise TypeError("expected a signal handler")
        previous = self.handlers.get(sig)
        self.handlers[sig] = handler
        return previous

    def raise_signal(self, sig):
        self.raised.append(sig)


def _install(hub, fake, main=True):
    return install_exit_hook(
        hub,
        getsignal=fake.getsignal,
        setsignal=fake.setsignal,
        raise_signal=fake.raise_signal,
        is_main_thread=lambda: main,
    )


async def test_sigterm_says_bye_to_streams_then_runs_server_handler():
    hub = RealtimeHub()
    stream = hub.open_stream("u1", "t", {"t/c/"})
    calls = []
    fake = FakeSignals({signal.SIGTERM: lambda s, f: calls.append(s), signal.SIGINT: None})
    _install(hub, fake)

    fake.handlers[signal.SIGTERM](signal.SIGTERM, None)
    assert calls == [signal.SIGTERM]
    await asyncio.wait_for(stream.queue.get(), timeout=1)
    assert stream.closed_reason == "shutdown"
    assert hub.closing.is_set()


async def test_default_handler_is_restored_and_signal_redelivered():
    hub = RealtimeHub()
    fake = FakeSignals({signal.SIGTERM: signal.SIG_DFL, signal.SIGINT: signal.SIG_IGN})
    _install(hub, fake)

    fake.handlers[signal.SIGTERM](signal.SIGTERM, None)
    assert fake.handlers[signal.SIGTERM] == signal.SIG_DFL
    assert fake.raised == [signal.SIGTERM]

    assert fake.handlers[signal.SIGINT] == signal.SIG_IGN


async def test_uninstall_restores_and_off_main_thread_is_noop():
    hub = RealtimeHub()
    server = lambda s, f: None  # noqa: E731
    fake = FakeSignals({signal.SIGTERM: server, signal.SIGINT: server})
    uninstall = _install(hub, fake)
    assert fake.handlers[signal.SIGTERM] is not server
    uninstall()
    assert fake.handlers[signal.SIGTERM] is server

    _install(hub, fake, main=False)()
    assert fake.handlers[signal.SIGTERM] is server


async def test_ignored_signal_does_not_close_streams():
    hub = RealtimeHub()
    fake = FakeSignals({signal.SIGTERM: signal.SIG_IGN})
    uninstall = _install(hub, fake)
    try:
        handler = fake.handlers[signal.SIGTERM]
        if callable(handler):
            handler(signal.SIGTERM, None)
        await asyncio.sleep(0)
        assert not hub.closing.is_set()
    finally:
        uninstall()


async def test_preserves_signal_handler_installed_by_native_code():
    # getsignal returns None for a handler Python cannot represent or restore.
    fake = FakeSignals({signal.SIGTERM: None, signal.SIGINT: signal.SIG_IGN})
    uninstall = _install(RealtimeHub(), fake)
    assert fake.handlers[signal.SIGTERM] is None
    uninstall()
    assert fake.handlers[signal.SIGTERM] is None


def test_closed_app_loop_does_not_prevent_original_signal_handler():
    calls = []
    fake = FakeSignals({signal.SIGTERM: lambda s, f: calls.append(s)})

    async def install():
        return _install(RealtimeHub(), fake)

    uninstall = asyncio.run(install())
    try:
        fake.handlers[signal.SIGTERM](signal.SIGTERM, None)
        assert calls == [signal.SIGTERM]
    finally:
        uninstall()
