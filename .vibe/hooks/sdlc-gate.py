"""SDLC plan gate for Mistral Vibe (pre_tool hook).

Denies file edits to code paths unless the current git branch is the
feature branch (<slug>) whose change folder docs/sdlc/*-<slug>/plan.md
literally reads "Status: approved". Docs, skill and config areas stay
writable so intent/spec/plan artifacts can always be produced. Bug-fix
branches (fix/*, hotfix/*) skip the plan requirement entirely, matching
the AGENTS.md rule that medium-to-critical bug fixes go straight to code.

Escape hatch: SDLC_GATE=0 disables the gate for the session.
Contract: JSON payload on stdin; empty stdout = allow, JSON on stdout =
structured decision. See .vibe/hooks.toml.
"""

import json
import os
import re
import subprocess
import sys

CODE_PREFIXES = (
    "tests/", "tools/", ".github/",
)
CODE_FILES = {
    "__init__.py", "sync.py", "dialog.py",
    "build.sh", "manifest.json", "config.json",
    "requirements-dev.txt",
}
APPROVED = re.compile(r"^\s*Status:\s*approved\s*$", re.MULTILINE)
FIX_BRANCH_PREFIXES = ("fix/", "hotfix/")

DENY_HELP = (
    "Code edits need an approved plan first (SDLC chain: refine-idea -> "
    "gather-requirements -> research-options -> plan-implementation). "
    "Work on the '<slug>' feature branch (one branch per feature) whose "
    "docs/sdlc/<date>-<slug>/plan.md reads 'Status: approved', or start "
    "Vibe with SDLC_GATE=0 to disable this gate for the session."
)


def is_code_path(rel):
    rel = rel.replace(os.sep, "/")
    top = rel.split("/", 1)[0]
    return rel in CODE_FILES or any(rel.startswith(p) for p in CODE_PREFIXES)


def is_fix_branch(branch):
    return any(
        branch == p.rstrip("/") or branch.startswith(p)
        for p in FIX_BRANCH_PREFIXES
    )


def slug_of(branch):
    slug = branch.rsplit("/", 1)[-1]
    slug = re.sub(r"-[0-9a-f]{6,}$", "", slug)
    return slug


def branch_of(cwd):
    try:
        out = subprocess.run(
            ["git", "branch", "--show-current"],
            cwd=cwd, capture_output=True, text=True, timeout=10,
        )
        return out.stdout.strip() if out.returncode == 0 else ""
    except Exception:
        return ""


def plan_approved(cwd, slug):
    base = os.path.join(cwd, "docs", "sdlc")
    if not os.path.isdir(base):
        return False
    for folder in os.listdir(base):
        if folder != slug and not folder.endswith("-" + slug):
            continue
        plan = os.path.join(base, folder, "plan.md")
        if os.path.isfile(plan):
            try:
                if APPROVED.search(open(plan, encoding="utf-8").read()):
                    return True
            except OSError:
                continue
    return False


def deny(reason):
    print(json.dumps({"decision": "deny", "reason": reason}))
    sys.exit(0)


def main():
    if os.environ.get("SDLC_GATE") == "0":
        sys.exit(0)

    try:
        payload = json.load(sys.stdin)
    except Exception:
        sys.exit(0)  # unreadable payload: don't guess a target

    tool_input = payload.get("tool_input") or {}
    raw = tool_input.get("file_path") or tool_input.get("path") or ""
    if not raw:
        sys.exit(0)

    cwd = payload.get("cwd") or os.getcwd()
    target = raw if os.path.isabs(raw) else os.path.join(cwd, raw)
    target = os.path.normpath(target)
    try:
        rel = os.path.relpath(target, cwd)
    except ValueError:
        sys.exit(0)
    if rel.startswith(".."):
        sys.exit(0)  # outside this project: not our gate

    if not is_code_path(rel):
        sys.exit(0)

    branch = branch_of(cwd)
    if not branch:
        deny("Not on a feature branch. %s" % DENY_HELP)
    if is_fix_branch(branch):
        sys.exit(0)  # bug-fix branch: no plan.md required
    slug = slug_of(branch)
    if not plan_approved(cwd, slug):
        deny(
            "No docs/sdlc/*-%s/plan.md with 'Status: approved' found. %s"
            % (slug, DENY_HELP)
        )

    sys.exit(0)  # allow


if __name__ == "__main__":
    main()
