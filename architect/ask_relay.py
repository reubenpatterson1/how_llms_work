"""Relay for /api/ask/<name>: passes allowed calls on to the ask service over HTTPS."""

import os
import tempfile
import threading

import requests
from flask import Blueprint, Response, abort, jsonify, request

bp = Blueprint("ask_relay", __name__)

ALLOWED = {
    "me": "GET",
    "log": "GET",
    "healthz": "GET",
    "transcribe": "POST",
    "answer": "POST",
    "feedback": "POST",
    "speech": "GET",
    "video": "GET",
}
MAX_BODY = 2_097_152

_pem_lock = threading.Lock()
_pem_cache = (None, None)  # (pem_text, path)


def _pem_path(pem_text):
    """Return the path of a mode-600 temp file holding pem_text, reused while unchanged."""
    global _pem_cache
    with _pem_lock:
        cached_text, cached_path = _pem_cache
        if cached_text != pem_text or not cached_path or not os.path.exists(cached_path):
            fd, path = tempfile.mkstemp(prefix="ask-relay-", suffix=".pem")
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(pem_text)
            if cached_path:
                try:
                    os.unlink(cached_path)
                except OSError:
                    pass
            _pem_cache = (pem_text, path)
        return _pem_cache[1]


def _no_store(resp):
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _json(payload, status=200):
    return _no_store(jsonify(payload)), status


@bp.route("/api/ask/<name>", methods=["GET", "POST"])
def relay(name):
    url = os.environ.get("ASK_SERVICE_URL", "").strip()
    key = os.environ.get("ASK_SERVICE_KEY", "").strip()
    pem = os.environ.get("ASK_SERVICE_CERT_PEM", "")
    if not url.startswith("https://") or not key or not pem:
        abort(404)
    if ALLOWED.get(name) != request.method:
        abort(404)

    if request.content_length is not None and request.content_length > MAX_BODY:
        return _json({"error": "too_long"}, 413)
    body = request.get_data()
    if len(body) > MAX_BODY:
        return _json({"error": "too_long"}, 413)

    headers = {"X-Ask-Key": key}
    for h in ("Content-Type", "X-Ask-Invite", "X-Requested-With"):
        v = request.headers.get(h)
        if v:
            headers[h] = v

    try:
        upstream = requests.request(
            request.method,
            f"{url.rstrip('/')}/{name}",
            params=list(request.args.items(multi=True)),
            data=body,
            headers=headers,
            timeout=(3, 60) if name in ("transcribe", "answer") else (3, 5),
            allow_redirects=False,
            verify=_pem_path(pem),
        )
    except Exception:
        if name == "me":
            return _json({"allowed": False})
        return _json({"error": "failed"}, 502)

    if name == "me" and upstream.status_code != 200:
        return _json({"allowed": False})

    content_type = upstream.headers.get("Content-Type") or "application/json"
    resp = Response(upstream.content, status=upstream.status_code, headers={"Content-Type": content_type})
    return _no_store(resp)
