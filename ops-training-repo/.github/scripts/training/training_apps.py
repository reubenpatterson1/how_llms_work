#!/usr/bin/env python3
"""Validate learner app folders under apps/ and build their Application manifests.

Subcommands: changed, validate, field, manifest. Exit 0 on success, 1 on any
reported problem, 2 on usage errors. Never prints text matched as a credential.
"""

import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys

import yaml

APP_RE = r"^app-[0-9a-f]{6}$"
LOGIN_RE = r"^[a-z0-9](?:[a-z0-9]|-(?=[a-z0-9])){0,38}$"
HEALTH_RE = r"^/[A-Za-z0-9._~/-]{0,255}$"
PORT_MIN = 1024
PORT_MAX = 65535
SIZE_CAP = 5242880
IMAGE_PLACEHOLDER = "IMAGE_SET_BY_WORKFLOW"
NAMESPACE = "training"
HOST_SUFFIX = "-training.tools.fubotv.net"
CERT_ARN = "arn:aws:acm:us-east-1:650127479436:certificate/18d4217b-cfa1-4420-8710-269e7cf37f36"
IMAGE_PREFIX = "ghcr.io/fubotv/ops_training_repo/"

HEX_RUN_RE = re.compile(rb"[0-9a-fA-F]{32,}")
SHA40_RE = r"[0-9a-f]{40}"
RANGE_RE = r"[0-9a-f]{40}\.\.[0-9a-f]{40}"

OWNER_INVALID = "OWNER file is missing or invalid: it must hold the owner's GitHub username on one line"
SHAPE_ERROR = "app.yaml: only containerPort and the healthcheck path may differ from the generated file"
PORT_ERROR = "app.yaml: containerPort must be a whole number from 1024 to 65535"
HEALTH_ERROR = "app.yaml: healthcheck path must start with / and use only letters, digits and . _ ~ / -"
BASE_UNAVAILABLE = "base commit is not available; cannot check OWNER"

FORBIDDEN_PATTERNS = [".env", ".env.*", ".npmrc", ".netrc", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*"]


def application(app, port, health, needs_secret, image):
    spec = {
        "image": image,
        "replicas": 1,
        "resources": {"requests": {"cpu": "50m", "memory": "64Mi"}, "limits": {"memory": "128Mi"}},
        "ports": [{"name": "http", "containerPort": port}],
        "healthcheck": {"path": health, "portName": "http"},
    }
    if needs_secret:
        spec["env"] = [
            {
                "name": "OPENWEATHER_API_KEY",
                "valueFrom": {
                    "secretKeyRef": {
                        "name": f"{app}-openweather",
                        "key": "OPENWEATHER_API_KEY",
                        "optional": True,
                    }
                },
            }
        ]
    spec["ingress"] = {
        "enabled": True,
        "host": f"{app}{HOST_SUFFIX}",
        "path": "/",
        "portName": "http",
        "tls": {"certificateArn": CERT_ARN},
    }
    return {
        "apiVersion": "app.smo.tools.fubotv.net/v1alpha1",
        "kind": "Application",
        "metadata": {"name": app, "namespace": NAMESPACE},
        "spec": spec,
    }


def yaml_safety_errors(text):
    errors = []

    def add(msg):
        if msg not in errors:
            errors.append(msg)

    stack = []
    documents = 0
    try:
        for ev in yaml.parse(text, Loader=yaml.SafeLoader):
            if isinstance(ev, yaml.DocumentStartEvent):
                documents += 1
            if isinstance(ev, yaml.AliasEvent) or getattr(ev, "anchor", None) is not None:
                add("app.yaml: aliases and anchors are not allowed")
            if getattr(ev, "tag", None) is not None:
                add("app.yaml: explicit tags are not allowed")
            is_node = isinstance(
                ev, (yaml.ScalarEvent, yaml.MappingStartEvent, yaml.SequenceStartEvent, yaml.AliasEvent)
            )
            if is_node and stack and stack[-1][0] == "map":
                if stack[-1][1]:
                    if not isinstance(ev, yaml.ScalarEvent):
                        add("app.yaml: mapping keys must be single values, not lists or maps")
                    elif ev.value == "<<":
                        add("app.yaml: merge keys (<<) are not allowed")
                    elif ev.value in stack[-1][2]:
                        add("app.yaml: duplicate key in a mapping")
                    else:
                        stack[-1][2].add(ev.value)
                stack[-1][1] = not stack[-1][1]
            if isinstance(ev, yaml.MappingStartEvent):
                stack.append(["map", True, set()])
            elif isinstance(ev, yaml.SequenceStartEvent):
                stack.append(["seq"])
            elif isinstance(ev, (yaml.MappingEndEvent, yaml.SequenceEndEvent)):
                stack.pop()
    except (yaml.YAMLError, RecursionError, MemoryError) as e:
        mark = getattr(e, "problem_mark", None)
        line = mark.line + 1 if mark is not None else 1
        add(f"app.yaml is not valid YAML (line {line})")
        return errors
    if documents > 1:
        add("app.yaml: only one YAML document is allowed")
    return errors


def parse_owner(data):
    """Return the lowercased login held by OWNER bytes, or None if invalid."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if text.endswith("\n"):
        text = text[:-1]
    if text.endswith("\r"):
        text = text[:-1]
    if "\n" in text or "\r" in text:
        return None
    login = text.strip(" \t").lower()
    if re.fullmatch(LOGIN_RE, login):
        return login
    return None


def exact_equal(a, b):
    if isinstance(a, dict):
        return (
            isinstance(b, dict)
            and set(a) == set(b)
            and all(exact_equal(a[k], b[k]) for k in a)
        )
    if isinstance(a, list):
        return (
            isinstance(b, list)
            and len(a) == len(b)
            and all(exact_equal(x, y) for x, y in zip(a, b))
        )
    return type(a) is type(b) and a == b


def _dig(obj, *path):
    for p in path:
        if isinstance(p, int):
            if not isinstance(obj, list) or p >= len(obj):
                return None
        elif not isinstance(obj, dict) or p not in obj:
            return None
        obj = obj[p]
    return obj


def _scan_tree(path):
    """Return (symlinks, size, regular_files, all_names) with paths relative to path, using /."""
    symlinks = []
    files = []
    names = []
    size = 0
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
        rel_dir = os.path.relpath(dirpath, path)
        prefix = "" if rel_dir == "." else rel_dir.replace(os.sep, "/") + "/"
        for d in sorted(dirnames):
            if os.path.islink(os.path.join(dirpath, d)):
                symlinks.append(prefix + d)
        for f in sorted(filenames):
            full = os.path.join(dirpath, f)
            names.append(prefix + f)
            if os.path.islink(full):
                symlinks.append(prefix + f)
            else:
                files.append(prefix + f)
                size += os.lstat(full).st_size
    return sorted(symlinks), size, sorted(files), sorted(names)


def _git(args, cwd, text=True):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=text)


def _check_owner_rules(path, owner, base_ref, pr_author, errors):
    base_owner = None
    if base_ref is not None:
        if not re.fullmatch(SHA40_RE, base_ref):
            errors.append("--base-ref must be a 40-character commit SHA")
            return
        prefix = _git(["rev-parse", "--show-prefix"], cwd=path)
        if prefix.returncode != 0 or _git(["cat-file", "-e", f"{base_ref}^{{commit}}"], cwd=path).returncode != 0:
            errors.append(BASE_UNAVAILABLE)
            return
        rel = prefix.stdout.strip().rstrip("/")
        spec = f"{base_ref}:{rel}/OWNER"
        if _git(["cat-file", "-e", spec], cwd=path).returncode == 0:
            shown = _git(["show", spec], cwd=path, text=False)
            if shown.returncode != 0:
                errors.append(BASE_UNAVAILABLE)
                return
            base_owner = parse_owner(shown.stdout)
            if base_owner is None:
                errors.append("the OWNER file on the base commit is invalid; ask an instructor")
                return
            if owner != base_owner:
                errors.append("OWNER cannot change in a PR; ask an instructor.")
            if pr_author is not None and pr_author.strip().lower() != base_owner:
                errors.append(
                    f"Only the owner ({base_owner}) can change this app; an instructor can merge it instead."
                )
            return
    if pr_author is not None and base_owner is None and pr_author.strip().lower() != owner:
        errors.append("The PR author must be the GitHub user named in OWNER.")


def validate_dir(path, base_ref=None, pr_author=None):
    app = os.path.basename(os.path.normpath(path))
    errors = []

    # A symlinked folder (or a symlinked parent in a relative path) is never followed.
    # Absolute paths are checked on the folder itself only, since their prefix may legitimately
    # contain links (for example a temp directory).
    norm = os.path.normpath(path)
    if os.path.isabs(norm):
        link = "." if os.path.islink(norm) else None
    else:
        link = None
        parts = norm.split(os.sep)
        for i in range(len(parts)):
            if os.path.islink(os.sep.join(parts[: i + 1])):
                link = "." if i == len(parts) - 1 else os.sep.join(parts[: i + 1]).replace(os.sep, "/")
                break
    if link is not None:
        return [f"symlinks are not allowed: {link}"], None

    # 1
    if not re.fullmatch(APP_RE, app):
        errors.append("folder name must look like app-xxxxxx (6 lowercase hex digits)")

    # 2
    symlinks, size, files, names = _scan_tree(path)
    unreadable = False
    for rel in symlinks:
        errors.append(f"symlinks are not allowed: {rel}")
        unreadable = True
    if size > SIZE_CAP:
        errors.append("folder is larger than 5 MiB")
        unreadable = True

    # 3
    for rel in names:
        base = rel.rsplit("/", 1)[-1]
        if base == ".env.example":
            continue
        if any(fnmatch.fnmatchcase(base, pat) for pat in FORBIDDEN_PATTERNS):
            errors.append(f"file is not allowed (it may hold a secret): {rel}")

    # 4
    if not unreadable:
        for rel in files:
            try:
                with open(os.path.join(path, rel), "rb") as fh:
                    data = fh.read()
                data.decode("utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if any(len(m.group()) != 64 for m in HEX_RUN_RE.finditer(data)):
                errors.append(f"file looks like it contains a credential (a long hex string): {rel}")

    # 5
    if not os.path.lexists(os.path.join(path, "Dockerfile")):
        errors.append("Dockerfile is missing")

    if unreadable:
        return errors, None

    # 6
    owner = None
    owner_path = os.path.join(path, "OWNER")
    if os.path.isfile(owner_path):
        with open(owner_path, "rb") as fh:
            owner = parse_owner(fh.read())
    if owner is None:
        errors.append(OWNER_INVALID)

    # 7
    port = health = None
    needs_secret = False
    yaml_path = os.path.join(path, "app.yaml")
    doc = None
    yaml_ok = False
    if not os.path.isfile(yaml_path):
        errors.append("app.yaml is missing")
    else:
        with open(yaml_path, "rb") as fh:
            raw = fh.read()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            errors.append("app.yaml is not valid YAML (line 1)")
        else:
            problems = yaml_safety_errors(text)
            errors.extend(problems)
            if not problems:
                try:
                    doc = yaml.safe_load(text)
                    yaml_ok = True
                except (yaml.YAMLError, ValueError, RecursionError, MemoryError) as e:
                    mark = getattr(e, "problem_mark", None)
                    line = mark.line + 1 if mark is not None else 1
                    errors.append(f"app.yaml is not valid YAML (line {line})")

    # 8
    if yaml_ok:
        port = _dig(doc, "spec", "ports", 0, "containerPort")
        health = _dig(doc, "spec", "healthcheck", "path")
        spec = _dig(doc, "spec")
        needs_secret = isinstance(spec, dict) and "env" in spec
        port_ok = type(port) is int and PORT_MIN <= port <= PORT_MAX
        health_ok = isinstance(health, str) and re.fullmatch(HEALTH_RE, health) is not None
        if not port_ok:
            errors.append(PORT_ERROR)
        if not health_ok:
            errors.append(HEALTH_ERROR)
        if port_ok and health_ok:
            expected = application(app, port, health, needs_secret, IMAGE_PLACEHOLDER)
            if not isinstance(doc, dict) or not exact_equal(expected, doc):
                errors.append(SHAPE_ERROR)
        elif not isinstance(doc, dict):
            errors.append(SHAPE_ERROR)

    # 9
    if owner is not None:
        _check_owner_rules(path, owner, base_ref, pr_author, errors)

    if errors:
        return errors, None
    return errors, {
        "app": app,
        "owner": owner,
        "port": port,
        "healthcheck_path": health,
        "needs_secret": needs_secret,
    }


def _report(app, errors):
    for e in errors:
        print(f"ERROR: apps/{app}: {e}", file=sys.stderr)


def cmd_changed(args):
    if not re.fullmatch(RANGE_RE, args.range):
        print("ERROR: --range must be two 40-character commit SHAs joined by ..", file=sys.stderr)
        return 1
    top = _git(["rev-parse", "--show-toplevel"], cwd=None)
    if top.returncode != 0:
        print("ERROR: not inside a git repository", file=sys.stderr)
        return 1
    toplevel = top.stdout.strip()
    diff = _git(["diff", "--name-only", "-z", "--no-renames", args.range, "--", "apps/"], cwd=toplevel, text=False)
    if diff.returncode != 0:
        print("ERROR: git diff failed for the given range", file=sys.stderr)
        return 1
    paths = [p.decode("utf-8", "replace") for p in diff.stdout.split(b"\0") if p]
    bad = False
    names = []
    for p in paths:
        parts = p.split("/")
        if len(parts) < 3 or not re.fullmatch(APP_RE, parts[1]):
            print(f"ERROR: {p}: changed path is not inside a valid apps/app-xxxxxx/ folder", file=sys.stderr)
            bad = True
        else:
            names.append(parts[1])
    if bad:
        return 1
    kept = []
    for name in sorted(set(names)):
        if os.path.isdir(os.path.join(toplevel, "apps", name)):
            kept.append(name)
        else:
            print(
                f"NOTICE: apps/{name} was deleted; its Application is not removed automatically.",
                file=sys.stderr,
            )
    print(json.dumps(kept, separators=(",", ":")))
    return 0


def cmd_validate(args):
    app = os.path.basename(os.path.normpath(args.dir))
    errors, facts = validate_dir(args.dir, args.base_ref, args.pr_author)
    if errors:
        _report(app, errors)
        return 1
    print(f"OK apps/{app} owner={facts['owner']}")
    return 0


def cmd_field(args):
    app = os.path.basename(os.path.normpath(args.dir))
    errors, facts = validate_dir(args.dir)
    if errors:
        _report(app, errors)
        return 1
    value = facts[args.name]
    if args.name == "needs_secret":
        value = "yes" if value else "no"
    print(value)
    return 0


def cmd_manifest(args):
    app = os.path.basename(os.path.normpath(args.dir))
    errors, facts = validate_dir(args.dir)
    if not re.fullmatch(re.escape(IMAGE_PREFIX + app) + r":[0-9a-f]{40}@sha256:[0-9a-f]{64}", args.image):
        errors.append(
            f"--image must be {IMAGE_PREFIX}{app}:<40-hex sha>@sha256:<64-hex digest>"
        )
    if errors:
        _report(app, errors)
        return 1
    manifest = application(app, facts["port"], facts["healthcheck_path"], facts["needs_secret"], args.image)
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="training_apps.py")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("changed")
    p.add_argument("--range", required=True)
    p = sub.add_parser("validate")
    p.add_argument("dir")
    p.add_argument("--base-ref")
    p.add_argument("--pr-author")
    p = sub.add_parser("field")
    p.add_argument("dir")
    p.add_argument("name", choices=["port", "healthcheck_path", "needs_secret", "owner"])
    p = sub.add_parser("manifest")
    p.add_argument("dir")
    p.add_argument("--image", required=True)
    args = parser.parse_args(argv)
    return {"changed": cmd_changed, "validate": cmd_validate, "field": cmd_field, "manifest": cmd_manifest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
