from __future__ import annotations

import argparse
import hmac
import os
import secrets
import threading
from dataclasses import dataclass
from pathlib import Path

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
ROLES = ("tester", "owner")


@dataclass(frozen=True)
class Invite:
    code: str
    name: str
    role: str


def new_code(n: int = 20) -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(n))


def add_invite(path: Path, name: str, role: str = "tester") -> Invite:
    if not name or "\t" in name or "\n" in name or len(name.splitlines()) != 1:
        raise ValueError("invalid name")
    if role not in ROLES:
        raise ValueError("unknown role")
    invite = Invite(new_code(), name, role)
    needs_newline = False
    try:
        with open(path, "rb") as existing:
            existing.seek(0, os.SEEK_END)
            if existing.tell() > 0:
                existing.seek(-1, os.SEEK_END)
                needs_newline = existing.read(1) != b"\n"
    except FileNotFoundError:
        pass
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a") as fh:
        if needs_newline:
            fh.write("\n")
        fh.write(f"{invite.code}\t{invite.name}\t{invite.role}\n")
    os.chmod(path, 0o600)
    return invite


class InviteStore:
    def __init__(self, path: Path):
        self._path = Path(path)
        self._sig = None
        self._invites: list[Invite] = []
        self._lock = threading.Lock()

    def _load(self) -> None:
        try:
            st = self._path.stat()
        except FileNotFoundError:
            self._sig = None
            self._invites = []
            return
        sig = (st.st_mtime_ns, st.st_size)
        if sig == self._sig:
            return
        invites = []
        for line in self._path.read_text().splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            fields = line.split("\t")
            if len(fields) < 3 or fields[2] not in ROLES:
                continue
            invites.append(Invite(fields[0], fields[1], fields[2]))
        self._sig = sig
        self._invites = invites

    def lookup(self, code: str | None) -> Invite | None:
        if not code:
            return None
        with self._lock:
            self._load()
            found = None
            for invite in self._invites:
                if hmac.compare_digest(invite.code.encode(), code.encode()):
                    found = invite
            return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ask_service.invites")
    sub = parser.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add")
    add.add_argument("--file", required=True)
    add.add_argument("--name", required=True)
    add.add_argument("--base-url", required=True)
    add.add_argument("--role", default="tester", choices=ROLES)
    args = parser.parse_args(argv)
    invite = add_invite(Path(args.file), args.name, args.role)
    print(f"{args.base_url}?ask={invite.code}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
