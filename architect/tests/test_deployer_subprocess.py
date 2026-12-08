from unittest.mock import patch, MagicMock
import pytest
from architect.deployer import docker_build, docker_push, kubectl_apply, EcrAuthError, DeployError


def _completed(returncode=0, stdout="", stderr=""):
    cp = MagicMock()
    cp.returncode = returncode
    cp.stdout = stdout
    cp.stderr = stderr
    return cp


def test_docker_build_invokes_correct_command_with_amd64_platform(tmp_path):
    with patch("architect.deployer.subprocess.run", return_value=_completed(0, "ok", "")) as run:
        docker_build("img:tag", str(tmp_path))
    args = run.call_args.args[0]
    assert args[0:5] == ["docker", "build", "--platform", "linux/amd64", "-t"]
    assert args[5] == "img:tag"
    assert args[6] == str(tmp_path)


def test_docker_build_platform_override(tmp_path):
    with patch("architect.deployer.subprocess.run", return_value=_completed(0, "ok", "")) as run:
        docker_build("img:tag", str(tmp_path), platform="linux/arm64")
    args = run.call_args.args[0]
    assert "--platform" in args
    assert args[args.index("--platform") + 1] == "linux/arm64"


def test_docker_build_raises_on_failure(tmp_path):
    with patch("architect.deployer.subprocess.run", return_value=_completed(1, "", "build failed")):
        with pytest.raises(DeployError):
            docker_build("img:tag", str(tmp_path))


def test_docker_push_raises_ecr_auth_error_on_no_basic_auth():
    with patch("architect.deployer.subprocess.run", return_value=_completed(1, "", "no basic auth credentials")):
        with pytest.raises(EcrAuthError) as exc:
            docker_push("registry.example/img:tag", region="us-east-1", registry="registry.example")
        assert "aws ecr get-login-password" in str(exc.value)


def test_docker_push_raises_ecr_auth_error_on_denied():
    with patch("architect.deployer.subprocess.run", return_value=_completed(1, "", "denied: User: arn:... is not authorized")):
        with pytest.raises(EcrAuthError):
            docker_push("registry.example/img:tag", region="us-east-1", registry="registry.example")


def test_docker_push_raises_generic_deploy_error_on_other_failure():
    with patch("architect.deployer.subprocess.run", return_value=_completed(1, "", "manifest unknown")):
        with pytest.raises(DeployError):
            docker_push("registry.example/img:tag", region="us-east-1", registry="registry.example")


def test_kubectl_apply_invokes_correct_command(tmp_path):
    yaml_path = tmp_path / "deploy.yaml"
    yaml_path.write_text("apiVersion: v1\nkind: Pod\n")
    with patch("architect.deployer.subprocess.run", return_value=_completed(0, "applied", "")) as run:
        kubectl_apply(str(yaml_path))
    args = run.call_args.args[0]
    assert args == ["kubectl", "apply", "-f", str(yaml_path)]


def test_kubectl_apply_raises_on_failure(tmp_path):
    yaml_path = tmp_path / "deploy.yaml"
    yaml_path.write_text("bad")
    with patch("architect.deployer.subprocess.run", return_value=_completed(1, "", "the YAML is invalid")):
        with pytest.raises(DeployError):
            kubectl_apply(str(yaml_path))


# ---- ECR login refresh + subprocess timeouts (2026-12-08) ----

import subprocess
from architect.deployer import ecr_login

TOKEN = "SECRET-ECR-TOKEN-0123456789"
REGION = "us-east-1"
REGISTRY = "registry.example"
IMAGE = "registry.example/architect-builds/app:abc123"
AWS_LOGIN = ("aws", "ecr", "get-login-password")
DOCKER_LOGIN = ("docker", "login")
AWS_DESCRIBE = ("aws", "ecr", "describe-repositories")
DOCKER_PUSH = ("docker", "push")


class _FakeRun:
    """Stand-in for subprocess.run: answers by argv prefix and records every call."""

    def __init__(self, responses):
        self.responses = responses  # list of (argv-prefix tuple, result or exception instance)
        self.calls = []             # list of (argv list, kwargs dict)

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), kwargs))
        for prefix, result in self.responses:
            if tuple(argv[:len(prefix)]) == prefix:
                if isinstance(result, BaseException):
                    raise result
                return result
        raise AssertionError(f"unexpected command: {argv}")

    def argvs(self):
        return [argv for argv, _ in self.calls]


def _login_ok():
    return [(AWS_LOGIN, _completed(0, TOKEN + "\n", "")), (DOCKER_LOGIN, _completed(0, "Login Succeeded\n", ""))]


def test_ecr_login_runs_aws_then_docker_login_with_token_on_stdin():
    fake = _FakeRun(_login_ok())
    with patch("architect.deployer.subprocess.run", fake):
        assert ecr_login(REGION, REGISTRY) is None
    assert fake.argvs() == [
        ["aws", "ecr", "get-login-password", "--region", REGION],
        ["docker", "login", "--username", "AWS", "--password-stdin", REGISTRY],
    ]
    aws_kwargs, login_kwargs = fake.calls[0][1], fake.calls[1][1]
    assert "input" not in aws_kwargs
    assert login_kwargs["input"] == TOKEN
    for _, kwargs in fake.calls:
        assert kwargs.get("shell") is not True
        assert kwargs["timeout"] == 60
        assert kwargs["capture_output"] is True and kwargs["text"] is True
    assert all(TOKEN not in arg for argv in fake.argvs() for arg in argv)


def test_ecr_login_aws_failure_raises_deploy_error_with_stderr():
    fake = _FakeRun([(AWS_LOGIN, _completed(255, "", "Unable to locate credentials\n"))])
    with patch("architect.deployer.subprocess.run", fake):
        with pytest.raises(DeployError) as exc:
            ecr_login(REGION, REGISTRY)
    assert str(exc.value) == "aws ecr get-login-password failed: Unable to locate credentials"
    assert len(fake.calls) == 1


def test_ecr_login_empty_token_raises_without_docker_login():
    fake = _FakeRun([(AWS_LOGIN, _completed(0, "  \n", ""))])
    with patch("architect.deployer.subprocess.run", fake):
        with pytest.raises(DeployError) as exc:
            ecr_login(REGION, REGISTRY)
    assert str(exc.value) == "aws ecr get-login-password returned an empty token"
    assert len(fake.calls) == 1


def test_ecr_login_docker_failure_redacts_token():
    fake = _FakeRun([
        (AWS_LOGIN, _completed(0, TOKEN + "\n", "")),
        (DOCKER_LOGIN, _completed(1, "", f"Error response from daemon: login attempt with {TOKEN} failed\n")),
    ])
    with patch("architect.deployer.subprocess.run", fake):
        with pytest.raises(DeployError) as exc:
            ecr_login(REGION, REGISTRY)
    msg = str(exc.value)
    assert TOKEN not in msg
    assert msg == ("docker login to registry.example failed: "
                   "Error response from daemon: login attempt with [REDACTED] failed")


def test_ecr_login_aws_timeout_maps_to_deploy_error():
    fake = _FakeRun([(AWS_LOGIN, subprocess.TimeoutExpired(cmd=["aws"], timeout=60))])
    with patch("architect.deployer.subprocess.run", fake):
        with pytest.raises(DeployError) as exc:
            ecr_login(REGION, REGISTRY)
    assert str(exc.value) == "aws ecr get-login-password timed out after 60s"
    assert exc.value.__cause__ is None and exc.value.__suppress_context__ is True


def test_ecr_login_docker_timeout_maps_to_deploy_error():
    fake = _FakeRun([
        (AWS_LOGIN, _completed(0, TOKEN + "\n", "")),
        (DOCKER_LOGIN, subprocess.TimeoutExpired(cmd=["docker", "login"], timeout=60, output=TOKEN)),
    ])
    with patch("architect.deployer.subprocess.run", fake):
        with pytest.raises(DeployError) as exc:
            ecr_login(REGION, REGISTRY)
    assert str(exc.value) == "docker login timed out after 60s"
    assert exc.value.__cause__ is None and exc.value.__suppress_context__ is True


def test_docker_push_logs_in_before_repo_check_and_push():
    fake = _FakeRun(_login_ok() + [
        (AWS_DESCRIBE, _completed(0, "{}", "")),
        (DOCKER_PUSH, _completed(0, "pushed\n", "")),
    ])
    with patch("architect.deployer.subprocess.run", fake):
        out = docker_push(IMAGE, region=REGION, registry=REGISTRY)
    assert out == "pushed\n"
    assert [argv[:3] for argv in fake.argvs()] == [
        ["aws", "ecr", "get-login-password"],
        ["docker", "login", "--username"],
        ["aws", "ecr", "describe-repositories"],
        ["docker", "push", IMAGE],
    ]
    assert fake.calls[3][1]["timeout"] == 900


def test_docker_push_swallows_login_failure_and_still_pushes():
    fake = _FakeRun([
        (AWS_LOGIN, _completed(255, "", "The SSO session associated with this profile has expired\n")),
        (AWS_DESCRIBE, _completed(0, "{}", "")),
        (DOCKER_PUSH, _completed(0, "pushed\n", "")),
    ])
    with patch("architect.deployer.subprocess.run", fake):
        out = docker_push(IMAGE, region=REGION, registry=REGISTRY)
    assert out == "pushed\n"
    assert ["docker", "push", IMAGE] in fake.argvs()
    assert not any(argv[:2] == ["docker", "login"] for argv in fake.argvs())


def test_docker_push_swallows_login_timeout_and_still_pushes():
    fake = _FakeRun([
        (AWS_LOGIN, subprocess.TimeoutExpired(cmd=["aws"], timeout=60)),
        (AWS_DESCRIBE, _completed(0, "{}", "")),
        (DOCKER_PUSH, _completed(0, "pushed\n", "")),
    ])
    with patch("architect.deployer.subprocess.run", fake):
        assert docker_push(IMAGE, region=REGION, registry=REGISTRY) == "pushed\n"


def test_docker_push_auth_marker_still_raises_ecr_auth_error_after_login():
    fake = _FakeRun(_login_ok() + [
        (AWS_DESCRIBE, _completed(0, "{}", "")),
        (DOCKER_PUSH, _completed(1, "", "denied: Your authorization token has expired. Reauthenticate and try again.\n")),
    ])
    with patch("architect.deployer.subprocess.run", fake):
        with pytest.raises(EcrAuthError) as exc:
            docker_push(IMAGE, region=REGION, registry=REGISTRY)
    msg = str(exc.value)
    assert ("aws ecr get-login-password --region us-east-1 | "
            "docker login --username AWS --password-stdin registry.example") in msg
    assert "authorization token has expired" in msg
    assert TOKEN not in msg


def test_docker_push_timeout_maps_to_deploy_error():
    fake = _FakeRun(_login_ok() + [
        (AWS_DESCRIBE, _completed(0, "{}", "")),
        (DOCKER_PUSH, subprocess.TimeoutExpired(cmd=["docker", "push", IMAGE], timeout=900)),
    ])
    with patch("architect.deployer.subprocess.run", fake):
        with pytest.raises(DeployError) as exc:
            docker_push(IMAGE, region=REGION, registry=REGISTRY)
    assert type(exc.value) is DeployError
    assert str(exc.value) == "docker push timed out after 900s"


def test_docker_build_passes_900s_timeout(tmp_path):
    with patch("architect.deployer.subprocess.run", return_value=_completed(0, "ok", "")) as run:
        docker_build("img:tag", str(tmp_path))
    assert run.call_args.kwargs["timeout"] == 900


def test_docker_build_timeout_maps_to_deploy_error(tmp_path):
    boom = subprocess.TimeoutExpired(cmd=["docker", "build"], timeout=900)
    with patch("architect.deployer.subprocess.run", side_effect=boom):
        with pytest.raises(DeployError) as exc:
            docker_build("img:tag", str(tmp_path))
    assert str(exc.value) == "docker build timed out after 900s"


@pytest.mark.parametrize("responses", [
    # docker login fails and echoes the token -> raised by ecr_login
    [(AWS_LOGIN, _completed(0, TOKEN + "\n", "")),
     (DOCKER_LOGIN, _completed(1, "", f"bad password {TOKEN}"))],
    # docker login times out with the token attached to the exception
    [(AWS_LOGIN, _completed(0, TOKEN + "\n", "")),
     (DOCKER_LOGIN, subprocess.TimeoutExpired(cmd=["docker", "login"], timeout=60, output=TOKEN))],
], ids=["login-stderr", "login-timeout"])
def test_token_never_in_ecr_login_exception(responses):
    with patch("architect.deployer.subprocess.run", _FakeRun(responses)):
        with pytest.raises(DeployError) as exc:
            ecr_login(REGION, REGISTRY)
    assert TOKEN not in str(exc.value)
    assert TOKEN not in repr(exc.value)


@pytest.mark.parametrize("push_result", [
    _completed(1, "", "manifest unknown"),
    _completed(1, "", "no basic auth credentials"),
    subprocess.TimeoutExpired(cmd=["docker", "push", IMAGE], timeout=900),
], ids=["generic", "auth-marker", "timeout"])
def test_token_never_in_docker_push_exception(push_result):
    fake = _FakeRun(_login_ok() + [
        (AWS_DESCRIBE, _completed(0, "{}", "")),
        (DOCKER_PUSH, push_result),
    ])
    with patch("architect.deployer.subprocess.run", fake):
        with pytest.raises(DeployError) as exc:
            docker_push(IMAGE, region=REGION, registry=REGISTRY)
    assert TOKEN not in str(exc.value)
    assert TOKEN not in repr(exc.value)


def test_docker_push_prints_swallowed_login_failure_to_stderr_without_token(capsys):
    fake = _FakeRun([
        (AWS_LOGIN, _completed(0, TOKEN + "\n", "")),
        (DOCKER_LOGIN, _completed(1, "", f"Error response from daemon: login attempt with {TOKEN} failed\n")),
        (AWS_DESCRIBE, _completed(0, "{}", "")),
        (DOCKER_PUSH, _completed(0, "pushed\n", "")),
    ])
    with patch("architect.deployer.subprocess.run", fake):
        assert docker_push(IMAGE, region=REGION, registry=REGISTRY) == "pushed\n"
    err = capsys.readouterr().err
    assert ("[Deployer] ECR login failed: docker login to registry.example failed: "
            "Error response from daemon: login attempt with [REDACTED] failed") in err
    assert TOKEN not in err


def test_ecr_login_aws_oserror_maps_to_deploy_error():
    fake = _FakeRun([(AWS_LOGIN, FileNotFoundError(2, "No such file or directory: 'aws'"))])
    with patch("architect.deployer.subprocess.run", fake):
        with pytest.raises(DeployError) as exc:
            ecr_login(REGION, REGISTRY)
    assert "could not run" in str(exc.value)
    assert "No such file" not in str(exc.value)


def test_docker_push_swallows_login_oserror_and_still_pushes():
    fake = _FakeRun([
        (AWS_LOGIN, FileNotFoundError(2, "No such file or directory: 'aws'")),
        (AWS_DESCRIBE, _completed(0, "{}", "")),
        (DOCKER_PUSH, _completed(0, "pushed\n", "")),
    ])
    with patch("architect.deployer.subprocess.run", fake):
        out = docker_push(IMAGE, region=REGION, registry=REGISTRY)
    assert out == "pushed\n"
    assert ["docker", "push", IMAGE] in fake.argvs()
