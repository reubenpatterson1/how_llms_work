import ast
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BANNED = ("datetime.UTC", "import tomllib", "typing import Self", "except*")


_BAD = re.compile(r"\.(png|jpe?g|mp4|wav|key|pem|engine)$")


def flag_bad_paths(paths):
    return [p for p in paths if _BAD.search(p) or "identities/" in p or "secrets/" in p]


def test_no_media_or_secrets_tracked():
    out = subprocess.run(["git", "ls-files", "."], cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout.splitlines()
    assert out
    assert flag_bad_paths(out) == []


def test_flag_bad_paths_detects_planted_names():
    planted = ["x.png", "identities/a", "secrets/k", "ok.py"]
    assert flag_bad_paths(planted) == ["x.png", "identities/a", "secrets/k"]


def test_service_sources_are_python_310():
    files = (list((ROOT / "video_service").glob("*.py")) + list((ROOT / "tools").glob("*.py"))
             + list((ROOT / "tools" / "staging").glob("*.py")))
    assert files
    for f in files:
        src = f.read_text()
        ast.parse(src, filename=str(f), feature_version=(3, 10))
        for b in BANNED:
            assert b not in src, f"{f.name} contains {b}"


def test_service_imports_without_gpu_stack():
    mods = sorted(p.stem for p in (ROOT / "video_service").glob("*.py")
                  if p.stem not in ("wsgi", "__init__"))
    code = (
        "import sys, importlib\n"
        "class F:\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name.split('.')[0] in ('torch','flash_head','librosa','cv2','imageio','soxr'):\n"
        "            raise ImportError(name)\n"
        "sys.meta_path.insert(0, F())\n"
        "import video_service\n"
        f"for m in {mods!r}:\n"
        "    importlib.import_module('video_service.' + m)\n"
    )
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
