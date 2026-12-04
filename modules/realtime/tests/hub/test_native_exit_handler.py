import signal

from sm_realtime.hub.exit_signal import install_exit_hook
from sm_realtime.hub.hub import RealtimeHub


async def test_preserves_signal_handler_installed_by_native_code():
    # getsignal returns None for a handler Python cannot represent or restore.
    handlers = {signal.SIGTERM: None, signal.SIGINT: signal.SIG_IGN}

    def setsignal(signum, handler):
        if handler is None:
            raise TypeError("expected a signal handler")
        previous = handlers[signum]
        handlers[signum] = handler
        return previous

    uninstall = install_exit_hook(
        RealtimeHub(), getsignal=handlers.get, setsignal=setsignal, is_main_thread=lambda: True
    )
    uninstall()
    assert handlers[signal.SIGTERM] is None
