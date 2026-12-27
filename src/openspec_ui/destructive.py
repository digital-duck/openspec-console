"""Spots tool calls that look like they destroy something, so that Accept All does not answer them.

This reads the text of a call. It is a precaution, not a guard: a script or a program the agent runs can delete
things without any of these words appearing. It errs towards asking."""

from __future__ import annotations

import re
import shlex
from typing import Any, Optional

# a command word on its own: `rm -r x`, `/bin/rm`, `xargs rm`, `git rm`; not `--rm`, `form` or `rm.txt`
_COMMAND = r"(?<![\w.-])(?:rm|rmdir|unlink|shred|truncate|mkfs(?:\.\w+)?|wipefs|dropdb|sudo)(?![\w.-])"
_GIT = r"\bgit\b[^|;&\n]*?\s"  # `git`, its own options, then what follows
_PATTERNS = (
    _COMMAND,
    r"\bdd\b[^|;&\n]*\bof=",
    r"\s-delete\b",  # find
    _GIT + r"reset\b[^|;&\n]*--hard",
    _GIT + r"(?:clean|restore)\b",
    _GIT + r"checkout\b[^|;&\n]*\s(?:--(?=\s|$)|\.(?=\s|$)|-f\b|--force)",
    _GIT + r"push\b[^|;&\n]*(?:\s-f\b|--force|--delete|--mirror|\s:\S|\s\+\S)",
    _GIT + r"(?:branch|tag)\b[^|;&\n]*\s(?:-D|-d|--delete)\b",
    _GIT + r"stash\s+(?:drop|clear)\b",
    r"(?i:\bdelete\s+from\b)",
    r"(?i:\bdrop\s+(?:table|database|schema|view|index|column|collection)\b)",
    r"(?i:\btruncate\s+table\b)",
    r"\b(?:rmtree|rmSync|rmdirSync|unlinkSync|removedirs|drop_all|dropDatabase|deleteMany)\b",
    r"\bos\.(?:remove|unlink|rmdir)\b|\.unlink\(",
    r"\b(?:docker|podman)\b[^|;&\n]*\bprune\b",
    r"\bdocker(?:\s+|-)compose\b[^|;&\n]*\sdown\b[^|;&\n]*(?:\s-[A-Za-z]*v\b|\s--volumes\b)",  # removes the volumes
    r"\b(?:kubectl|helm|gh|aws|gcloud|az)\b[^|;&\n]*\s(?:delete|uninstall|rm)\b",
    r"\bterraform\b[^|;&\n]*\bdestroy\b",
)
_DESTRUCTIVE = re.compile("|".join(f"(?:{p})" for p in _PATTERNS))
_TOOL_NAME = re.compile(r"delete|remove|destroy|drop|trash|truncate", re.IGNORECASE)


# Cleaning up after a test run is routine, and only these kinds are let through (anything else in the command is still judged):
#  - scratch folders: `rm -rf "$d"` after `d=$(mktemp -d)`, or `rm -rf /tmp/x`;
#  - Docker containers and networks by plain name: `docker rm -f test-db`; never volumes, `-v`, prune, or computed targets;
#  - generated leftovers in the working folder, by relative path: `rm -rf .pytest_cache build`; never after a `cd`.
# The `rm` must be the command itself: behind `xargs`, `ssh`, `docker exec`, `git` or the like, its targets or its place are not
# what the text shows. Everything else, above all a path outside the working folder and the scratch folders, still waits.
_RM = re.compile(r"(?<![\w.-])(rm|rmdir)(?![\w.-])([^;&|\n]*)")
_MKTEMP = re.compile(r"(?<![\w$])(\w+)=[\"']?(?:\$\(|`)\s*mktemp\b")
_TEMP_ROOTS = ("/tmp/", "/var/tmp/", "$TMPDIR/", "${TMPDIR}/")
_REDIRECT = re.compile(r"^\d*[<>]|^&>")
_DOCKER_RM = re.compile(r"docker\s+(?:(?:container|network)\s+)?")  # all that may stand before the `rm` of a Docker cleanup
_PLAIN_RM = re.compile(r"(?:command\s+)?(?:(?:/usr)?/bin/)?")  # the same for any other
_LEAD = re.compile(r"\s*(?:(?:then|do|else|\{|!)\s+)*")  # shell words a command may follow
_ELSEWHERE = re.compile(r"(?<![\w.-])(?:ssh|exec|xargs|chroot|nsenter)(?![\w.-])")
_DOCKER_NAME = re.compile(r"[A-Za-z0-9][\w.-]*")
_LEFTOVERS = {".pytest_cache", "__pycache__", ".mypy_cache", ".ruff_cache", ".tox", "htmlcov", ".coverage", "build", "dist", "tmp"}
_PART = re.compile(r"\.?\w[\w.-]*")
_CD = re.compile(r"(?<![\w.-])(?:cd|pushd)(?![\w.-])")


def _temp_variables(command: str) -> set[str]:
    """Variables set once, from `mktemp`, and to nothing else."""
    return {v for v in _MKTEMP.findall(command) if len(re.findall(rf"(?<![\w$]){v}=", command)) == 1}


def _in_temp(target: str, variables: set[str]) -> bool:
    if not target or ".." in target.split("/") or re.search(r"[*?\[`]|\$\(", target):
        return False
    for v in variables:
        if re.fullmatch(rf"\$(?:{v}|\{{{v}\}})(?:/[^$]+)?", target):
            return True
    return any(target.startswith(r) and len(target) > len(r) and "$" not in target[len(r):] for r in _TEMP_ROOTS)


def _leftover(target: str) -> bool:
    """A relative path, going through a name that a test or build run generates. No `..`, `~`, `$`, glob or absolute path."""
    path = target[2:] if target.startswith("./") else target
    parts = path.rstrip("/").split("/")
    return all(_PART.fullmatch(p) and p != ".." for p in parts) and any(p in _LEFTOVERS or p.endswith(".egg-info") for p in parts)


def _own_words(before: str) -> str:
    """What stands before an `rm` in its own simple command."""
    segment = re.split(r"[;&|\n(`]", before.replace("\\\n", " "))[-1]
    return segment[_LEAD.match(segment).end():]


def _inside_another(before: str) -> bool:
    """Whether the `rm` is in a script handed to a command that runs it somewhere else, such as `ssh host 'a; rm -rf build; b'`."""
    if not _ELSEWHERE.search(before):
        return False
    try:
        shlex.split(before)
    except ValueError:  # a quote is still open
        return True
    return "<<" in before


def _scratch_cleanup(match: re.Match[str], command: str, variables: set[str]) -> bool:
    before = command[:match.start()]
    own = _own_words(before)
    docker = _DOCKER_RM.fullmatch(own)
    if not (docker or _PLAIN_RM.fullmatch(own)) or _inside_another(before):
        return False
    try:
        words = [w for w in shlex.split(match.group(2)) if not _REDIRECT.match(w)]
    except ValueError:
        return False
    flags = [w for w in words if w.startswith("-")]
    targets = [w for w in words if not w.startswith("-")]
    if docker:  # `docker rm`, `docker container rm`, `docker network rm`: -f and plain names only
        return bool(targets) and all(f in ("-f", "--force") for f in flags) and all(_DOCKER_NAME.fullmatch(t) for t in targets)
    if any(not re.fullmatch(r"-[rRfvdI]+|--(?:recursive|force|verbose|dir)", f) for f in flags):
        return False
    if not targets:
        return False
    if all(_in_temp(t, variables) for t in targets):
        return True
    # a relative path means the working folder only until a `cd` has gone somewhere else
    return not _CD.search(before) and all(_leftover(t) for t in targets)


def _without_scratch_cleanup(command: str) -> str:
    variables = _temp_variables(command)
    return _RM.sub(lambda m: " " if _scratch_cleanup(m, command, variables) else m.group(0), command)


def looks_destructive(tool: str, inp: dict[str, Any]) -> Optional[str]:
    """What in this call looks destructive, or None. File writes and edits are ordinary work and are not flagged."""
    if tool == "Bash":
        found = _DESTRUCTIVE.search(_without_scratch_cleanup(str(inp.get("command") or "")))
        return " ".join(found.group(0).split())[:60] if found else None
    return tool if _TOOL_NAME.search(tool) else None
