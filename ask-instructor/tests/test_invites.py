import os
import re

import pytest

from ask_service.invites import ALPHABET, Invite, InviteStore, add_invite, new_code


def test_new_code():
    c = new_code()
    assert len(c) == 20 and set(c) <= set(ALPHABET) and c != new_code()


def test_add_and_lookup(tmp_path):
    f = tmp_path / "invites.tsv"
    inv = add_invite(f, "Ana Lopez", "owner")
    assert InviteStore(f).lookup(inv.code) == Invite(inv.code, "Ana Lopez", "owner")
    assert oct(f.stat().st_mode & 0o777) == "0o600"


def test_add_rejects_bad_input(tmp_path):
    for name, role in [("", "tester"), ("a\tb", "tester"), ("a\nb", "tester"), ("Ana", "wizard")]:
        with pytest.raises(ValueError):
            add_invite(tmp_path / "i.tsv", name, role)


def test_unknown_and_empty(tmp_path):
    s = InviteStore(tmp_path / "missing.tsv")
    assert s.lookup("X") is None and s.lookup(None) is None and s.lookup("") is None


def test_removed_line_stops_working(tmp_path):
    f = tmp_path / "i.tsv"
    a = add_invite(f, "A")
    s = InviteStore(f)
    assert s.lookup(a.code)
    f.write_text("")
    os.utime(f, ns=(1, 1))
    assert s.lookup(a.code) is None


def test_malformed_lines_skipped(tmp_path):
    f = tmp_path / "i.tsv"
    f.write_text("# c\n\nonlycode\nABC\tBo\twizard\nGOOD\tCy\ttester\n")
    s = InviteStore(f)
    assert s.lookup("GOOD").name == "Cy" and s.lookup("ABC") is None and s.lookup("onlycode") is None


def test_cli_prints_link(tmp_path, capsys):
    from ask_service import invites

    invites.main(["add", "--file", str(tmp_path / "i.tsv"), "--name", "Di", "--base-url", "https://x.test/part4/"])
    out = capsys.readouterr().out.strip()
    assert re.fullmatch(r"https://x\.test/part4/\?ask=[A-Z2-9]{20}", out)


def test_add_after_file_without_final_newline(tmp_path):
    f = tmp_path / "i.tsv"
    f.write_text("GOOD\tCy\ttester")
    new = add_invite(f, "Di")
    assert InviteStore(f).lookup("GOOD").name == "Cy"
    assert InviteStore(f).lookup(new.code).name == "Di"


def test_add_rejects_other_line_breaks(tmp_path):
    for name in ["Ana\rLopez", "Ana\r", "Ana\x0b", "Ana\x85"]:
        with pytest.raises(ValueError):
            add_invite(tmp_path / "i.tsv", name)
