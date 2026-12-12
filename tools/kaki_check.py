#!/usr/bin/env python3
"""Kaki repository hygiene check (synced from KAKI-SPACE/Kaki-Stack process/; edit the master there).

Run before opening or updating a pull request:  python3 tools/kaki_check.py
It checks the "definition of done" in AGENTS.md that a script can check:

  1. CHANGES.md exists and this branch adds an entry to it.
  2. Every Markdown document this branch adds has a doc header; changed ones get a warning without one.
  3. A Git copy of a Confluence master (header master=confluence:...) changed on this branch is flagged,
     so the PR says which Confluence version it copies.
  4. OPEN.md exists and has its table.
  5. bdgen/ and satbuild/ submodules are not more than 14 days behind the tool's main (when reachable).

Errors exit 1; warnings exit 0. Standard library only. GitHub Actions is off in KAKI-SPACE, so this script and
the daily brief are the checks.
"""
import argparse
import datetime as dt
import os
import re
import subprocess
import sys

HEADER = re.compile(r"<!--\s*doc:(.*?)-->", re.S)
ENTRY = re.compile(r"^## \d{4}-\d{2}-\d{2} · (routine|notable|significant|backfilled) · ", re.M)
SKIP_NAMES = {"CHANGES.md", "OPEN.md", "AGENTS.md", "AGENTS.common.md", "CLAUDE.md", "pull_request_template.md", "README.md", "INDEX.md", "LICENSE.md"}
GENERATED_PARTS = ("/out/", "/results", "/generated/", "/_build/", "/node_modules/", "/vendor/")
TOOL_SUBMODULES = {"bdgen": 14, "satbuild": 14}


def git(*args, check=True):
    r = subprocess.run(["git", *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(r.stderr.strip())
    return r.stdout.strip()


def base_ref(arg):
    if arg:
        return arg
    for ref in ("origin/main", "origin/master", "main"):
        if subprocess.run(["git", "rev-parse", "--verify", "-q", ref], capture_output=True).returncode == 0:
            return ref
    return None


def parse_header(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            head = f.read(2000)
    except OSError:
        return None
    m = HEADER.search(head)
    if not m:
        return None
    return dict(re.findall(r'(\w+)=("[^"]*"|\S+)', m.group(1)))


def is_doc(path):
    if not path.endswith(".md"):
        return False
    if os.path.basename(path) in SKIP_NAMES:
        return False
    p = "/" + path
    if any(part in p for part in GENERATED_PARTS):
        return False
    if p.startswith(("/bdgen/", "/satbuild/", "/vendor/")) or "/.claude/" in p or "/.agents/" in p:
        return False
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            if f.readline().strip() == "---":  # YAML front matter (skills, agents): a header would break it
                return False
    except OSError:
        pass
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", help="base ref to compare with (default origin/main)")
    args = ap.parse_args()
    os.chdir(git("rev-parse", "--show-toplevel"))
    errors, warnings = [], []

    base = base_ref(args.base)
    branch = git("rev-parse", "--abbrev-ref", "HEAD", check=False)
    added, changed = [], []
    if base and branch not in ("main", "master"):
        mb = git("merge-base", base, "HEAD", check=False)
        if mb:
            for line in git("diff", "--name-status", "--no-renames", mb, "HEAD").splitlines():
                st, _, path = line.partition("\t")
                (added if st == "A" else changed if st == "M" else []).append(path)
            status = subprocess.run(["git", "status", "--porcelain", "-uall"], capture_output=True, text=True).stdout
            for line in status.splitlines():  # not stripped: the first column can be a space
                path = line[3:]
                (added if line.startswith("??") or line[0] == "A" else changed).append(path)
    elif branch in ("main", "master"):
        warnings.append("you are on main: branch first; never push to main")

    # 1. CHANGES.md
    if not os.path.exists("CHANGES.md"):
        errors.append("CHANGES.md is missing")
    else:
        text = open("CHANGES.md", encoding="utf-8").read()
        if (added or changed) and "CHANGES.md" not in added + changed:
            errors.append("this branch changes files but adds no CHANGES.md entry (see AGENTS.md, definition of done 1)")
        if not ENTRY.search(text):
            warnings.append("CHANGES.md has no entry in the form '## YYYY-MM-DD · routine|notable|significant · ...'")

    # 2. doc headers
    for path in added:
        if is_doc(path) and os.path.exists(path) and parse_header(path) is None:
            errors.append(f"new document without a doc header: {path}")
    for path in changed:
        if is_doc(path) and os.path.exists(path) and parse_header(path) is None:
            warnings.append(f"changed document has no doc header (add one when you next edit it): {path}")

    # 3. Git copies of Confluence masters
    for path in added + changed:
        if path.endswith(".md") and os.path.exists(path):
            h = parse_header(path) or {}
            if h.get("master", "").startswith("confluence"):
                warnings.append(f"{path} is a Git copy of a Confluence master: change Confluence first and name the "
                                "page version in the PR")

    # 4. OPEN.md
    if not os.path.exists("OPEN.md"):
        errors.append("OPEN.md is missing")
    elif "| ID |" not in open("OPEN.md", encoding="utf-8").read():
        warnings.append("OPEN.md has no table header '| ID | Since | Type | Item | Owner | Link |'")

    # 5. tool pins
    for sub, days in TOOL_SUBMODULES.items():
        if not os.path.isdir(os.path.join(sub, ".git")) and not os.path.isfile(os.path.join(sub, ".git")):
            continue
        try:
            pinned = git("-C", sub, "log", "-1", "--format=%ct", "HEAD")
            subprocess.run(["git", "-C", sub, "fetch", "-q", "--depth=1", "origin", "main"],
                           capture_output=True, timeout=60)
            latest = git("-C", sub, "log", "-1", "--format=%ct", "FETCH_HEAD")
            lag = (int(latest) - int(pinned)) / 86400
            if lag > days:
                warnings.append(f"{sub}/ is pinned {lag:.0f} days behind the tool's main: bump it by PR")
        except Exception as e:  # network or shallow-clone trouble: not this script's job to fail on
            warnings.append(f"could not check the {sub}/ pin ({e.__class__.__name__})")

    for w in warnings:
        print("warning:", w)
    for e in errors:
        print("error:  ", e)
    print(f"kaki_check: {len(errors)} error(s), {len(warnings)} warning(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
