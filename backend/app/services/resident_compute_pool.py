"""Store-lifetime process resources with exclusive, cancellation-safe leases.

No worker or timer starts until an admitted compute job acquires a lease.
Workers are reused by subsequent jobs and closed with the owning store.
"""
from concurrent.futures import ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from contextlib import contextmanager
import multiprocessing as mp
from threading import Lock
from weakref import WeakSet


_registry_lock = Lock()
_pools = WeakSet()


def release_idle_compute_pools():
    """Return idle process memory before the shared heavy-job admission check."""
    with _registry_lock:
        pools = tuple(_pools)
    return sum(pool.release_idle() for pool in pools)


class ComputeLease:
    def __init__(self, executor, stop):
        self.executor = executor
        self.stop = stop
        self.futures = set()

    def submit(self, fn, *args):
        future = self.executor.submit(fn,*args)
        self.futures.add(future)
        return future

    def drain(self):
        # The mapped source must remain live until every task releases it.
        pending = {f for f in self.futures if not f.done()}
        if pending:
            self.stop.set()
            for future in pending:
                future.cancel()
            wait(pending)
        self.futures.clear()


class ResidentComputePool:
    def __init__(self):
        self.lock = Lock()
        self.executor = None
        self.stop = None
        self.spec = None
        self.closed = False
        with _registry_lock:
            _pools.add(self)

    def _shutdown(self):
        if self.executor is not None:
            self.stop.set()
            self.executor.shutdown(wait=True,cancel_futures=True)
        self.executor = self.stop = self.spec = None

    @contextmanager
    def lease(self, workers, initializer, cancelled=None):
        while not self.lock.acquire(timeout=.1):
            if cancelled and cancelled():
                yield None
                return
        try:
            if self.closed:
                raise RuntimeError("计算资源已关闭")
            if cancelled and cancelled():
                yield None
                return
            if workers == 1:
                self._shutdown()
                yield None
                return
            spec = (workers,initializer)
            if self.spec != spec:
                self._shutdown()
                context = mp.get_context("spawn")
                self.stop = context.Event()
                self.executor = ProcessPoolExecutor(max_workers=workers,mp_context=context,
                                                     initializer=initializer,initargs=(self.stop,))
                self.spec = spec
            self.stop.clear()
            lease = ComputeLease(self.executor,self.stop)
            try:
                yield lease
            except BrokenProcessPool:
                lease.drain()
                self._shutdown()
                raise
            finally:
                lease.drain()
        finally:
            self.lock.release()

    def release_idle(self):
        if not self.lock.acquire(blocking=False):
            return False
        try:
            if self.executor is None:
                return False
            self._shutdown()
            return True
        finally:
            self.lock.release()

    def close(self):
        with self.lock:
            self.closed = True
            self._shutdown()
