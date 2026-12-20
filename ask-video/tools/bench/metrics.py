import math

FRAGMENT_S = 1.0


def first_frame_ms(times):
    if not times:
        return None
    return round(times[0] * 1000)


def speed(times, fps):
    n = len(times)
    if n < 2:
        return None
    den = times[-1] - times[0]
    if not den > 0:
        return None
    count = sum(1 for t in times if t > times[0])
    return round((count / fps) / den, 3)


def start_buffer_ms(times, fps, fragment_s=FRAGMENT_S):
    n = len(times)
    if n == 0:
        return None
    per = round(fps * fragment_s)
    frags = math.ceil(n / per)
    done = [times[min((k + 1) * per, n) - 1] for k in range(frags)]
    for b in range(1, frags + 1):
        if all(done[k] <= done[b - 1] + k * fragment_s + 1e-9
               for k in range(b, frags)):
            return round(b * fragment_s * 1000)
    return None
