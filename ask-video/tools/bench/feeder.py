import math
import time

PACE = 3.2
UNIT_S = 0.4


class Feeder:
    def __init__(self, duration_s, t0, pace=PACE, unit_s=UNIT_S,
                 clock=time.monotonic, sleep=time.sleep):
        self.duration_s = duration_s
        self.t0 = t0
        self.pace = pace
        self.unit_s = unit_s
        self.clock = clock
        self.sleep = sleep

    def available_s(self, now):
        if now < self.t0:
            return 0.0
        units = math.floor(round((now - self.t0) * self.pace / self.unit_s, 9)) + 1
        return min(self.duration_s, units * self.unit_s)

    def wait_for(self, media_s):
        need = min(media_s, self.duration_s)
        if need <= 0:
            return
        i = math.ceil(round(need / self.unit_s, 9)) - 1
        delay = self.t0 + i * self.unit_s / self.pace - self.clock()
        if delay > 0:
            self.sleep(delay)
