import re, subprocess
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
def test_no_secret_files_tracked():
    out = subprocess.run(["git", "ls-files", "ask-voice"], cwd=ROOT.parent, capture_output=True, text=True, check=True).stdout.splitlines()
    assert out and not [p for p in out if re.search(r"\.(wav|key|pem)$", p, re.I) or "voices/" in p or "secrets/" in p]
def test_gitignore():
    assert (ROOT / ".gitignore").read_text().split() == ["*.wav", "voices/", "*.key", "*.pem", "secrets/"]
def test_lock_is_placeholder_or_pinned():
    text = (ROOT / "requirements.lock.txt").read_text()
    assert text.startswith("# PLACEHOLDER") or all("==" in l for l in text.splitlines() if l and not l.startswith("#"))
