import logging
import multiprocessing
import os
import threading
import time

import pytest

from video_service import slots
from video_service.slots import SlotPool, spawn_start


class FakeProc:
    """Thread-backed stand-in for a render process speaking the Task 11 protocol."""

    def __init__(self, index, auto_ready=True):
        self.jobs_r, self.jobs_s = multiprocessing.Pipe(duplex=False)
        self.out_r, self.out_s = multiprocessing.Pipe(duplex=False)
        self.killed = threading.Event()
        self.gone = threading.Event()
        self.auto_ready = auto_ready
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def _run(self):
        try:
            if self.auto_ready:
                self.out_s.send(("ready", 1.0, 0.5))
            while not self.killed.is_set():
                if not self.jobs_r.poll(0.02):
                    continue
                msg = self.jobs_r.recv()
                if msg[0] == "stop":
                    break
                if msg[0] == "start":
                    self.out_s.send(("idle", msg[1]))
        except (EOFError, OSError):
            pass
        finally:
            self.gone.set()
            self.out_s.close()

    def is_alive(self):
        return not self.gone.is_set()

    def terminate(self):
        self.killed.set()

    def kill_now(self):
        self.killed.set()
        assert self.gone.wait(5)

    def join(self, timeout=None):
        self.gone.wait(timeout)


class Factory:
    def __init__(self):
        self.procs = []

    def __call__(self, index):
        p = FakeProc(index)
        self.procs.append((index, p))
        p.start()
        return p, p.jobs_s, p.out_r

    def latest(self, index):
        return [p for i, p in self.procs if i == index][-1]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def wait_for(cond, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture(autouse=True)
def no_background_supervision(monkeypatch):
    monkeypatch.setattr(slots, "SUPERVISE_S", 3600.0)


def make_pool(n, clock=None):
    f = Factory()
    pool = SlotPool(n, f, clock=clock or time.monotonic)
    pool.start()
    assert wait_for(lambda: all(s.warm for s in pool.slots))
    return pool, f


def test_not_ready_until_all_warm_then_ready_log(caplog):
    caplog.set_level(logging.INFO, logger="video_service.slots")

    class Gated(Factory):
        def __call__(self, index):
            p = FakeProc(index, auto_ready=False)
            self.procs.append((index, p))
            p.start()
            return p, p.jobs_s, p.out_r

    f = Gated()
    pool = SlotPool(3, f)
    pool.start()
    try:
        assert pool.state() == "not_ready"
        for i in range(2):
            f.latest(i).out_s.send(("ready", 1.0, 0.5))
        assert wait_for(lambda: sum(s.warm for s in pool.slots) == 2)
        assert pool.state() == "not_ready"
        assert "ready slots=3" not in caplog.text
        f.latest(2).out_s.send(("ready", 1.0, 0.5))
        assert wait_for(lambda: pool.state() == "ok")
        assert "ready slots=3 load_warm_s=1.5" in caplog.text
    finally:
        pool.stop()


def test_fifo_order_and_busy_after_wait():
    pool, _ = make_pool(2)
    try:
        held = pool.acquire(0.5)
        held2 = pool.acquire(0.5)
        assert held is not None and held2 is not None
        t0 = time.monotonic()
        assert pool.acquire(timeout=0.2) is None
        assert time.monotonic() - t0 >= 0.15
        got = []
        held_by = {}

        def waiter(name):
            s = pool.acquire(timeout=5)
            got.append(name)
            held_by[name] = s

        ta = threading.Thread(target=waiter, args=("a",))
        ta.start()
        assert wait_for(lambda: len(pool._waiters) == 1)
        tb = threading.Thread(target=waiter, args=("b",))
        tb.start()
        assert wait_for(lambda: len(pool._waiters) == 2)
        pool.release(held)
        assert wait_for(lambda: got == ["a"])
        pool.release(held2)
        assert wait_for(lambda: got == ["a", "b"])
        ta.join(5)
        tb.join(5)
    finally:
        pool.stop()


def test_waiters_capped_at_n():
    pool, _ = make_pool(1)
    try:
        held = pool.acquire(0.5)
        res = []
        t = threading.Thread(target=lambda: res.append(pool.acquire(timeout=5)))
        t.start()
        assert wait_for(lambda: len(pool._waiters) == 1)
        t0 = time.monotonic()
        assert pool.acquire(timeout=5) is None
        assert time.monotonic() - t0 < 1.0
        pool.release(held)
        t.join(5)
        assert res[0] is not None
        pool.release(res[0])
    finally:
        pool.stop()


def test_stuck_after_120s():
    clock = Clock()
    pool, _ = make_pool(2, clock)
    try:
        assert pool.state() == "ok"
        slot = pool.acquire(0.5)
        clock.t += 119
        assert pool.state() == "ok"
        clock.t += 2
        assert pool.state() == "stuck"
        pool.release(slot)
        assert pool.state() == "ok"
    finally:
        pool.stop()


def test_dead_process_restarted_and_ok_while_one_warm():
    clock = Clock()
    pool, f = make_pool(2, clock)
    try:
        f.latest(0).kill_now()
        pool.supervise_once()
        assert pool.slots[0].dead and not pool.slots[0].warm
        assert pool.state() == "ok"
        n = len(f.procs)
        clock.t += slots.RESTART_BACKOFF_S - 1
        pool.supervise_once()
        assert len(f.procs) == n
        clock.t += 1
        pool.supervise_once()
        assert len(f.procs) == n + 1
        assert wait_for(lambda: pool.slots[0].warm and not pool.slots[0].dead)
    finally:
        pool.stop()


def test_dead_held_slot_not_restarted_until_released():
    clock = Clock()
    pool, f = make_pool(1, clock)
    try:
        slot = pool.acquire(0.5)
        f.latest(0).kill_now()
        pool.supervise_once()
        clock.t += 60
        n = len(f.procs)
        pool.supervise_once()
        assert len(f.procs) == n and slot.dead
        with pytest.raises(EOFError):
            while True:
                slot.out.recv()
        pool.release(slot)
        pool.supervise_once()
        assert len(f.procs) == n + 1
        assert wait_for(lambda: pool.slots[0].warm)
    finally:
        pool.stop()


def test_release_kill_terminates_then_restarts():
    clock = Clock()
    pool, f = make_pool(1, clock)
    try:
        slot = pool.acquire(0.5)
        old = f.latest(0)
        pool.release(slot, kill=True)
        assert not old.is_alive() and slot.dead and not slot.warm
        assert pool.acquire(0.05) is None
        n = len(f.procs)
        clock.t += slots.RESTART_BACKOFF_S
        pool.supervise_once()
        assert len(f.procs) == n + 1
        assert wait_for(lambda: pool.slots[0].warm)
        assert pool.acquire(0.5) is not None
    finally:
        pool.stop()


def test_acquire_drains_stale_and_bumps_jid():
    pool, _ = make_pool(1)
    try:
        slot = pool.acquire(0.5)
        assert slot.jid == 1 and slot.held_since is not None
        with slot.send_lock:
            slot.jobs.send(("start", slot.jid, "src"))
        assert slot.out.poll(5)  # the idle is left unread
        pool.release(slot)
        assert slot.held_since is None
        slot = pool.acquire(0.5)
        assert slot.jid == 2
        assert not slot.out.poll(0)
    finally:
        pool.stop()


def test_stop_terminates_process_that_ignores_stop(monkeypatch):
    pool, f = make_pool(1)
    proc = f.latest(0)
    # a busy render process drops "stop"; emulate by blocking its loop
    proc.jobs_r.poll = lambda t=0: (time.sleep(0.02), False)[1]
    monkeypatch.setattr(slots, "STOP_JOIN_S", 0.1)
    pool.stop()
    assert proc.gone.wait(5)


class StubbornProc(FakeProc):
    """Ignores terminate(); only dies on kill(). join blocks on an optional gate."""

    def __init__(self, index):
        super().__init__(index)
        self.kill_called = threading.Event()
        self.join_gate = None

    def terminate(self):
        pass

    def kill(self):
        self.kill_called.set()
        self.killed.set()

    def join(self, timeout=None):
        if self.join_gate is not None and not self.kill_called.is_set():
            self.join_gate.wait(timeout)
        else:
            self.gone.wait(timeout)


def test_release_kill_escalates_and_no_respawn_while_alive(monkeypatch):
    monkeypatch.setattr(slots, "STOP_JOIN_S", 0.1)
    clock = Clock()
    made = []

    def factory(index):
        p = StubbornProc(index) if not made else FakeProc(index)
        made.append(p)
        p.start()
        return p, p.jobs_s, p.out_r

    pool = SlotPool(1, factory, clock=clock)
    pool.start()
    try:
        assert wait_for(lambda: pool.slots[0].warm)
        slot = pool.acquire(0.5)
        old = made[0]
        pool.release(slot, kill=True)
        assert old.kill_called.is_set() and not old.is_alive()
        clock.t += slots.RESTART_BACKOFF_S
        pool.supervise_once()
        assert len(made) == 2
        assert wait_for(lambda: pool.slots[0].warm)
    finally:
        pool.stop()


def test_no_respawn_over_alive_old_process():
    clock = Clock()
    made = []

    def factory(index):
        p = StubbornProc(index)
        made.append(p)
        p.start()
        return p, p.jobs_s, p.out_r

    pool = SlotPool(1, factory, clock=clock)
    pool.start()
    try:
        assert wait_for(lambda: pool.slots[0].warm)
        slot = pool.acquire(0.5)
        slot.dead = True  # as release(kill=True) marks it before reaping
        slot.died_at = clock.t
        pool.release(slot)
        clock.t += 60
        pool.supervise_once()
        assert len(made) == 1  # old process still alive: no respawn
        made[0].kill()
        assert made[0].gone.wait(5)
        pool.supervise_once()
        assert len(made) == 2
    finally:
        pool.stop()


def test_pool_usable_while_release_kill_is_joining():
    gate = threading.Event()
    made = []

    def factory(index):
        p = StubbornProc(index)
        p.join_gate = gate
        made.append(p)
        p.start()
        return p, p.jobs_s, p.out_r

    pool = SlotPool(2, factory)
    pool.start()
    try:
        assert wait_for(lambda: all(s.warm for s in pool.slots))
        slot = pool.acquire(0.5)
        t = threading.Thread(target=pool.release, args=(slot, True))
        t.start()
        assert wait_for(lambda: slot.dead)
        assert pool.state() == "ok"
        other = pool.acquire(0.5)
        assert other is not None and other is not slot
        pool.release(other)
        gate.set()
        t.join(10)
        assert not t.is_alive()
    finally:
        gate.set()
        for p in made:
            p.kill()
        pool.stop()


def test_failed_restart_is_retried_and_other_slots_supervised():
    clock = Clock()
    f = Factory()
    fail = {"on": False}

    def factory(index):
        if fail["on"]:
            fail["on"] = False
            raise OSError("EMFILE")
        return f(index)

    pool = SlotPool(2, factory, clock=clock)
    pool.start()
    try:
        assert wait_for(lambda: all(s.warm for s in pool.slots))
        f.latest(0).kill_now()
        fail["on"] = True
        pool.supervise_once()
        clock.t += slots.RESTART_BACKOFF_S
        pool.supervise_once()  # start_process raises; must not propagate
        assert pool.slots[0].dead
        f.latest(1).kill_now()  # other slot is still supervised afterwards
        clock.t += slots.RESTART_BACKOFF_S - 1
        pool.supervise_once()
        assert pool.slots[0].dead
        clock.t += 1
        pool.supervise_once()
        assert not pool.slots[0].dead and pool.slots[1].dead
        clock.t += slots.RESTART_BACKOFF_S
        pool.supervise_once()
        assert wait_for(lambda: all(s.warm and not s.dead for s in pool.slots))
    finally:
        pool.stop()


def test_spawn_start_passes_plain_dict():
    seen = {}

    class Proc:
        def __init__(self, target, args, daemon):
            seen["args"] = args
            seen["daemon"] = daemon

        def start(self):
            seen["started"] = True

    class Ctx:
        Process = Proc

        def Pipe(self, duplex=True):
            assert duplex is False
            return multiprocessing.Pipe(duplex=False)

    env = {"A": "b"}
    start = spawn_start("flashhead-lite", "warm.png", env, ctx=Ctx())
    env["A"] = "c"
    start(2)
    assert type(seen["args"][3]) is dict and seen["args"][3] == {"A": "b"}
    start = spawn_start("flashhead-lite", "warm.png", os.environ, ctx=Ctx())
    start(2)
    assert type(seen["args"][3]) is dict and seen["args"][3] == dict(os.environ)
    assert seen["args"][:3] == (2, "flashhead-lite", "warm.png")
    assert seen["daemon"] is True and seen["started"]


def test_reap_warns_when_process_survives_kill(monkeypatch, caplog):
    monkeypatch.setattr(slots, "STOP_JOIN_S", 0.01)

    class Immortal:
        def terminate(self):
            pass

        def kill(self):
            pass

        def join(self, timeout=None):
            pass

        def is_alive(self):
            return True

    SlotPool._reap(Immortal())
    assert "slot process survived kill" in caplog.text


def test_supervise_skips_spawn_after_stop():
    clock = Clock()
    pool, f = make_pool(1, clock)
    f.latest(0).kill_now()
    pool.supervise_once()
    n = len(f.procs)
    pool._stop_event.set()
    clock.t += 60
    pool.supervise_once()
    assert len(f.procs) == n
    pool.stop()
