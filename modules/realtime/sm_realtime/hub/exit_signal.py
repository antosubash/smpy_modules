"""Close open streams as soon as the server is told to stop.

uvicorn waits for open connections to finish *before* it runs the lifespan
shutdown, so ``on_shutdown`` alone would leave every SSE stream open until its
lifetime ran out or the graceful-shutdown timeout cancelled it. uvicorn
installs its SIGTERM/SIGINT handlers with ``signal.signal`` before lifespan
startup; chaining onto them from ``on_startup`` lets the hub say ``bye`` to
every stream first, and the server's own handler still runs.
"""

import asyncio
import logging
import signal
import threading
from collections.abc import Callable
from types import FrameType
from typing import Any

from sm_realtime.hub.hub import RealtimeHub

logger = logging.getLogger(__name__)
_SIGNALS = (signal.SIGTERM, signal.SIGINT)
type _Handler = Callable[[int, FrameType | None], Any] | int | signal.Handlers | None


def _close_streams(hub: RealtimeHub) -> None:
    if not hub.closing.is_set():
        hub.closing.set()
        hub.revoke(None, "shutdown")


def install_exit_hook(
    hub: RealtimeHub,
    *,
    getsignal: Callable[[int], _Handler] = signal.getsignal,
    setsignal: Callable[[int, _Handler], _Handler] = signal.signal,
    raise_signal: Callable[[int], None] = signal.raise_signal,
    is_main_thread: Callable[[], bool] = lambda: (
        threading.current_thread() is threading.main_thread()
    ),
) -> Callable[[], None]:
    """Chain a stream-closing step onto the current exit handlers; return the undo."""
    if not is_main_thread():
        # Test clients and embedded servers run the app off the main thread,
        # where signals cannot be handled; on_shutdown still closes streams.
        return lambda: None

    loop = asyncio.get_running_loop()
    previous: dict[int, _Handler] = {}

    def handler(signum: int, frame: FrameType | None) -> None:
        loop.call_soon_threadsafe(_close_streams, hub)
        chained = previous.get(signum)
        if callable(chained):
            chained(signum, frame)
        elif chained != signal.SIG_IGN:
            # The default action (terminate, or KeyboardInterrupt for SIGINT)
            # must still happen: restore it and deliver the signal again.
            setsignal(signum, signal.SIG_DFL if chained is None else chained)
            raise_signal(signum)

    for sig in _SIGNALS:
        try:
            previous[sig] = getsignal(sig)
            setsignal(sig, handler)
        except (ValueError, OSError) as exc:
            logger.debug("Cannot chain realtime exit hook on %s (%s)", sig, exc)
            previous.pop(sig, None)

    def uninstall() -> None:
        for sig, original in previous.items():
            try:
                if getsignal(sig) is handler:
                    setsignal(sig, original)
            except (ValueError, OSError):
                pass

    return uninstall
