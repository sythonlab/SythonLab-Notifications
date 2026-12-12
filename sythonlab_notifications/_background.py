"""Running a send in the background without losing its errors."""
import asyncio
import atexit
import logging
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable, Optional

logger = logging.getLogger('sythonlab_notifications')

_lock = threading.Lock()
_executor: Optional[ThreadPoolExecutor] = None


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    with _lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix='sythonlab-notifications')
        return _executor


def submit(label: str, function: Callable[..., Any], *args: Any, **kwargs: Any) -> Future:
    """
    Runs function(*args, **kwargs) in a worker thread and returns its Future. Nobody may be waiting for it, so a
    failure is logged here (with the label) in addition to being kept in the Future.
    """
    def run() -> Any:
        try:
            return function(*args, **kwargs)
        except Exception:
            logger.exception('Background %s failed', label)
            raise

    return _get_executor().submit(run)


def wait_for_pending() -> None:
    """Blocks until the background sends already queued have finished (it is also called when the process exits)."""
    global _executor
    with _lock:
        executor, _executor = _executor, None
    if executor is not None:
        executor.shutdown(wait=True)


atexit.register(wait_for_pending)


async def run_in_thread(function, *args, **kwargs):
    """Runs a blocking call in a worker thread and waits for it without blocking the event loop (asyncio)."""
    return await asyncio.to_thread(function, *args, **kwargs)
