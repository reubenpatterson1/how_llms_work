import subprocess
import threading

from common import nvidia_smi


class GpuSampler:
    def __init__(self, interval_s=0.5, run=subprocess.run):
        self.interval_s = interval_s
        self.run = run
        self.available = True
        self._first = True
        self._per_pid = {}
        self._any = None
        self._utils = []
        self._stop = threading.Event()
        self._thread = None

    def tick(self):
        apps = nvidia_smi(
            ["--query-compute-apps=pid,used_memory",
             "--format=csv,noheader,nounits"], run=self.run)
        util = nvidia_smi(
            ["--query-gpu=utilization.gpu",
             "--format=csv,noheader,nounits"], run=self.run)
        if self._first and apps is None:
            self.available = False
            return False
        self._first = False
        total = 0
        for row in apps or []:
            try:
                pid, mib = int(row[0]), int(float(row[1]))
            except (ValueError, IndexError):
                continue
            total += mib
            self._per_pid[pid] = max(self._per_pid.get(pid, 0), mib)
        if apps:
            self._any = total if self._any is None else max(self._any, total)
        if util:
            try:
                self._utils.append(float(util[0][0]))
            except (ValueError, IndexError):
                pass
        return True

    def _loop(self):
        while not self._stop.is_set():
            if not self.tick():
                break
            self._stop.wait(self.interval_s)

    def start(self):
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join()

    def peak_mib(self, pid):
        if not self.available:
            return None
        return self._per_pid.get(pid)

    def peak_any_mib(self):
        if not self.available:
            return None
        return self._any

    def util(self):
        if not self.available or not self._utils:
            return (None, None)
        return (round(sum(self._utils) / len(self._utils), 1),
                int(max(self._utils)))
