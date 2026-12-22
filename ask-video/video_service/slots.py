"""FIFO slot pool over render processes, with supervision (plan R52, R72-R75)."""
import collections
import logging
import multiprocessing
import threading
import time

from video_service import render

log = logging.getLogger("video_service.slots")

WAIT_S = 2.0
STUCK_S = 120.0
RESTART_BACKOFF_S = 5.0
DRAIN_S = 10.0
SUPERVISE_S = 1.0
STOP_JOIN_S = 2.0


class Slot:
    def __init__(self, index):
        self.index = index
        self.process = None
        self.jobs = None
        self.out = None
        self.warm = False
        self.dead = False
        self.held_since = None
        self.jid = 0
        self.send_lock = threading.Lock()
        self.died_at = None
        self.load_warm_s = 0.0


def spawn_start(model_name, warm_source, env, ctx=None):
    env = dict(env)
    ctx = ctx or multiprocessing.get_context("spawn")

    def start(index):
        jobs_recv, jobs_send = ctx.Pipe(duplex=False)
        out_recv, out_send = ctx.Pipe(duplex=False)
        process = ctx.Process(target=render.slot_main,
                              args=(index, model_name, warm_source, env, jobs_recv, out_send),
                              daemon=True)
        process.start()
        jobs_recv.close()
        out_send.close()
        return process, jobs_send, out_recv

    return start


class SlotPool:
    def __init__(self, n, start_process, clock=time.monotonic):
        self.n = n
        self._start_process = start_process
        self._clock = clock
        self.slots = [Slot(i) for i in range(n)]
        self._cond = threading.Condition()
        self._waiters = collections.deque()
        self._ever_warm = False
        self._stopped = False
        self._stop_event = threading.Event()
        self._supervisor = None

    def _spawn(self, slot):
        self._install(slot, self._start_process(slot.index))

    def _install(self, slot, started):
        with self._cond:
            slot.process, slot.jobs, slot.out = started
            slot.warm = False
            slot.dead = False
            slot.died_at = None
            out = slot.out
        threading.Thread(target=self._listen, args=(slot, out), daemon=True).start()

    def _listen(self, slot, out):
        try:
            while not self._stop_event.is_set():
                if not out.poll(0.1):
                    continue
                msg = out.recv()
                if msg[0] == "ready":
                    with self._cond:
                        if slot.out is not out:
                            return
                        slot.load_warm_s = msg[1] + msg[2]
                        slot.warm = True
                        if not self._ever_warm and all(s.warm for s in self.slots):
                            self._ever_warm = True
                            log.info("ready slots=%d load_warm_s=%.1f", self.n,
                                     max(s.load_warm_s for s in self.slots))
                        self._cond.notify_all()
                    return
        except (EOFError, OSError):
            return

    def start(self):
        for slot in self.slots:
            self._spawn(slot)
        self._supervisor = threading.Thread(target=self._supervise_loop, daemon=True)
        self._supervisor.start()

    def _supervise_loop(self):
        while not self._stop_event.wait(SUPERVISE_S):
            self.supervise_once()

    def supervise_once(self):
        # Only the supervisor thread (or a test calling this directly, never both) restarts
        # slots, so starting the process outside the lock cannot race another restart.
        with self._cond:
            now = self._clock()
            todo = []
            for slot in self.slots:
                if not slot.dead and not slot.process.is_alive():
                    slot.warm = False
                    slot.dead = True
                    slot.died_at = now
                if (slot.dead and slot.held_since is None and not slot.process.is_alive()
                        and now - slot.died_at >= RESTART_BACKOFF_S):
                    todo.append(slot)
            self._cond.notify_all()
        for slot in todo:
            if self._stop_event.is_set():
                return
            for end in (slot.jobs, slot.out):
                try:
                    end.close()
                except OSError:
                    pass
            try:
                self._spawn(slot)
            except Exception:
                log.exception("slot restart failed")
                with self._cond:
                    slot.died_at = self._clock()

    def state(self):
        with self._cond:
            if not self._ever_warm:
                return "not_ready"
            now = self._clock()
            if any(s.held_since is not None and now - s.held_since > STUCK_S
                   for s in self.slots):
                return "stuck"
            if not any(s.warm and not s.dead for s in self.slots):
                return "not_ready"
            return "ok"

    def _free(self):
        for slot in self.slots:
            if slot.held_since is None and slot.warm and not slot.dead:
                return slot
        return None

    def acquire(self, timeout=WAIT_S):
        deadline = time.monotonic() + timeout
        with self._cond:
            if self._stopped or len(self._waiters) >= self.n:
                return None
            ticket = object()
            self._waiters.append(ticket)
            try:
                while True:
                    if self._stopped:
                        return None
                    if self._waiters[0] is ticket:
                        slot = self._free()
                        if slot is not None:
                            break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return None
                    self._cond.wait(remaining)
            finally:
                self._waiters.remove(ticket)
                self._cond.notify_all()
            slot.held_since = self._clock()
            slot.jid += 1
            try:
                while slot.out.poll(0):
                    slot.out.recv()
            except (EOFError, OSError):
                pass
            return slot

    @staticmethod
    def _reap(process):
        process.terminate()
        process.join(STOP_JOIN_S)
        if process.is_alive():
            process.kill()
            process.join(STOP_JOIN_S)
            if process.is_alive():
                log.warning("slot process survived kill")

    def release(self, slot, kill=False):
        process = None
        with self._cond:
            if kill:
                process = slot.process
                slot.warm = False
                slot.dead = True
                slot.died_at = self._clock()
            slot.held_since = None
            self._cond.notify_all()
        if process is not None:
            # outside the lock; supervise_once will not respawn while it is still alive
            self._reap(process)

    def stop(self):
        self._stop_event.set()
        with self._cond:
            self._stopped = True
            self._cond.notify_all()
        if self._supervisor is not None:
            self._supervisor.join(STOP_JOIN_S + SUPERVISE_S)
        for slot in self.slots:
            if slot.process is None:
                continue
            if slot.send_lock.acquire(timeout=STOP_JOIN_S):
                try:
                    slot.jobs.send(("stop",))
                except (OSError, ValueError):
                    pass
                finally:
                    slot.send_lock.release()
            slot.process.join(STOP_JOIN_S)
            if slot.process.is_alive():
                self._reap(slot.process)
