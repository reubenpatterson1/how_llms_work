from ask_service.limits import Limiter


def test_busy_then_free():
    lim = Limiter()
    assert lim.start("a", True) is None and lim.start("a", True) == "busy"
    lim.finish("a")
    assert lim.start("a", True) is None


def test_rate_and_window():
    t = [0.0]
    lim = Limiter(per_hour=2, clock=lambda: t[0])
    for _ in range(2):
        assert lim.start("a", True) is None
        lim.finish("a")
    assert lim.start("a", True) == "rate"
    assert lim.start("b", True) is None
    t[0] = 3601.0
    assert lim.start("a", True) is None


def test_uncounted_never_rated():
    lim = Limiter(per_hour=1)
    for _ in range(5):
        assert lim.start("a", False) is None
        lim.finish("a")
