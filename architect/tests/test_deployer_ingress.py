import socket
from unittest.mock import patch, MagicMock
import pytest
from architect.deployer import poll_ingress, IngressTimeout


def _resp(status):
    r = MagicMock()
    r.status_code = status
    return r


def test_poll_returns_immediately_on_200():
    with patch("architect.deployer.requests.get", return_value=_resp(200)) as g:
        elapsed = poll_ingress("https://host.example/healthz", timeout_s=10, interval_s=1)
    assert elapsed >= 0
    assert g.call_count == 1


def test_poll_succeeds_after_initial_503():
    seq = [_resp(503), _resp(503), _resp(200)]
    with patch("architect.deployer.requests.get", side_effect=seq):
        with patch("architect.deployer.time.sleep"):
            elapsed = poll_ingress("https://host.example/healthz", timeout_s=10, interval_s=1)
    assert elapsed >= 0


def test_poll_raises_on_timeout():
    with patch("architect.deployer.requests.get", return_value=_resp(503)):
        with patch("architect.deployer.time.sleep"):
            with pytest.raises(IngressTimeout):
                poll_ingress("https://host.example/healthz", timeout_s=2, interval_s=1)


def test_poll_treats_302_as_success():
    with patch("architect.deployer.requests.get", return_value=_resp(302)):
        elapsed = poll_ingress("https://host.example/healthz", timeout_s=10, interval_s=1)
    assert elapsed >= 0


# ---- poll_ingress_via_alb / _ingress_address ----

from architect.deployer import poll_ingress_via_alb, _ingress_address


def _cp(returncode=0, stdout="", stderr=""):
    cp = MagicMock()
    cp.returncode = returncode
    cp.stdout = stdout
    cp.stderr = stderr
    return cp


def test_via_alb_requests_the_load_balancer_not_the_host():
    with patch("architect.deployer.subprocess.run", return_value=_cp(0, "lb.example.com\n")):
        with patch("architect.deployer.requests.get", return_value=_resp(200)) as g:
            elapsed = poll_ingress_via_alb("app-abc", "training", "app.example.com", "/healthz")
    assert isinstance(elapsed, float)
    url = g.call_args.args[0]
    assert url.startswith("https://lb.example.com")
    assert "app.example.com" not in url
    assert g.call_args.kwargs["headers"] == {"Host": "app.example.com"}
    assert g.call_args.kwargs["verify"] is False


def test_via_alb_waits_for_address():
    runs = [_cp(0, ""), _cp(0, "lb.example.com")]
    with patch("architect.deployer.subprocess.run", side_effect=runs):
        with patch("architect.deployer.requests.get", return_value=_resp(200)):
            with patch("architect.deployer.time.sleep"):
                elapsed = poll_ingress_via_alb("app-abc", "training", "app.example.com", "/healthz")
    assert elapsed >= 0


def test_via_alb_timeout_message_mentions_load_balancer():
    with patch("architect.deployer.subprocess.run", return_value=_cp(0, "lb.example.com")):
        with patch("architect.deployer.requests.get", return_value=_resp(503)):
            with patch("architect.deployer.time.sleep"):
                with pytest.raises(IngressTimeout) as ei:
                    poll_ingress_via_alb("app-abc", "training", "app.example.com", "/healthz", timeout_s=0)
    assert "load balancer" in str(ei.value)


def test_ingress_address_tuple_on_failure():
    with patch("architect.deployer.subprocess.run", side_effect=FileNotFoundError("no kubectl")):
        assert _ingress_address("app-abc", "training") == ("", "no kubectl")
    with patch("architect.deployer.subprocess.run", return_value=_cp(1, "lb.example.com", " Forbidden \n")):
        assert _ingress_address("app-abc", "training") == ("", "Forbidden")
    with patch("architect.deployer.subprocess.run", return_value=_cp(0, "lb.example.com\n")):
        assert _ingress_address("app-abc", "training") == ("lb.example.com", "")


@pytest.fixture(autouse=True)
def _dns_ok(request):
    if request.node.name in ("test_via_alb_dns_never_appears_times_out_with_dns_message",
                             "test_via_alb_returns_once_dns_resolves"):
        yield
        return
    with patch("architect.deployer.socket.getaddrinfo", return_value=[("x",)]):
        yield


def _clock():
    t = [0.0]
    def now():
        t[0] += 1.0
        return t[0]
    return now


def test_via_alb_dns_never_appears_times_out_with_dns_message():
    with patch("architect.deployer.subprocess.run", return_value=_cp(0, "lb.example.com")):
        with patch("architect.deployer.requests.get", return_value=_resp(200)):
            with patch("architect.deployer.socket.getaddrinfo", side_effect=socket.gaierror("nx")):
                with patch("architect.deployer.time.time", side_effect=_clock()):
                    with patch("architect.deployer.time.sleep"):
                        with pytest.raises(IngressTimeout) as ei:
                            poll_ingress_via_alb("app-abc", "training", "app.example.com", "/healthz", timeout_s=5)
    assert "DNS" in str(ei.value)


def test_via_alb_returns_once_dns_resolves():
    with patch("architect.deployer.subprocess.run", return_value=_cp(0, "lb.example.com")):
        with patch("architect.deployer.requests.get", return_value=_resp(200)):
            with patch("architect.deployer.socket.getaddrinfo",
                       side_effect=[socket.gaierror("nx"), [("x",)]]) as gai:
                with patch("architect.deployer.time.sleep"):
                    elapsed = poll_ingress_via_alb("app-abc", "training", "app.example.com", "/healthz")
    assert elapsed >= 0
    assert gai.call_count == 2


def test_via_alb_falls_back_to_host_when_kubectl_fails():
    with patch("architect.deployer.subprocess.run", return_value=_cp(1, "", "Forbidden")):
        with patch("architect.deployer.requests.get", return_value=_resp(200)) as g:
            elapsed = poll_ingress_via_alb("app-abc", "training", "app.example.com", "/healthz")
    assert elapsed >= 0
    assert g.call_args.args[0] == "https://app.example.com/healthz"


def test_via_alb_timeout_message_includes_kubectl_stderr():
    with patch("architect.deployer.subprocess.run", return_value=_cp(1, "", "Forbidden: no access")):
        with patch("architect.deployer.requests.get", return_value=_resp(503)):
            with patch("architect.deployer.time.sleep"):
                with pytest.raises(IngressTimeout) as ei:
                    poll_ingress_via_alb("app-abc", "training", "app.example.com", "/healthz", timeout_s=0)
    assert "kubectl said: Forbidden: no access" in str(ei.value)
