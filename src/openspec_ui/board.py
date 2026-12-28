"""The board: every registered repo's changes by how far each has come.

It shows what the repos' roadmap files say, after refreshing those that are out of date. What the files do not hold is read
beside them: the summary from the proposal, and for a change still being planned its artifacts from `openspec status`. Kept in
memory only, and all of it can be rebuilt.
"""

from __future__ import annotations

import json
import re
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional

from zinet import load_graph

from .phase import _NAME
from .roadmap import ROADMAP_FILE, Fingerprint, RoadmapError, RoadmapTool, _markdown

STAGES = {"planning": "Planning", "ready": "Ready to apply", "in_progress": "In progress", "complete": "Complete"}
ARTIFACT_STATES = {"done": "written", "skipped": "skipped", "ready": "next", "blocked": "waiting"}  # as `openspec status` says it -> ours
REPOS_MAX_AGE = 60.0  # seconds: an open board does not list the registered repos at every check
STATUS_TIMEOUT = 10.0
SUMMARY_LENGTH = 240


def stage(state: str, tasks: dict[str, int]) -> Optional[str]:
    """The column of a change, from its state in the roadmap and its tasks. None: not on the board (planned, not created)."""
    if state in ("complete", "archived"):
        return state
    if state != "active":
        return None
    return "planning" if not tasks["total"] else "in_progress" if tasks["done"] else "ready"


def _plain(text: str) -> str:
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)  # a link keeps its text
    text = re.sub(r"`|\*\*|(?<!\w)__|__(?!\w)", "", text)
    text = re.sub(r"(?<![\w*])\*(\S[^*]*)\*(?![\w*])", r"\1", text)
    return " ".join(text.split())


def summary(proposal: str) -> Optional[str]:
    """The first paragraph under "Why", as one line of plain text."""
    lines: list[str] = []
    inside = fenced = False
    for line in re.sub(r"<!--.*?-->", "", proposal, flags=re.S).splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced:
            continue
        heading = re.match(r"#{1,6}\s+(.*)", line)
        if heading:
            if lines or inside:
                break
            inside = heading.group(1).strip(" #").lower() == "why"
        elif inside and line.strip():
            lines.append(re.sub(r"^\s*(?:[-*+>]|\d+[.)])\s+", "", line))
        elif lines:
            break
    text = _plain(" ".join(lines))
    if len(text) > SUMMARY_LENGTH:
        text = text[:SUMMARY_LENGTH + 1].rsplit(" ", 1)[0][:SUMMARY_LENGTH].rstrip(" ,;:.") + "..."
    return text or None


class Board:
    def __init__(self, roadmaps: RoadmapTool, openspec: str = "openspec") -> None:
        self.roadmaps, self.openspec = roadmaps, openspec
        self._lock = threading.Lock()  # two open pages ask at once; the second finds the work done
        self._loaded: dict[str, tuple[tuple[int, int], list[dict[str, Any]]]] = {}
        self._chains: dict[tuple[str, str], tuple[Optional[Fingerprint], Optional[list[dict[str, str]]]]] = {}

    def _cards(self, repo: str, base: Path) -> list[dict[str, Any]]:
        """The repo's changes as its roadmap file has them; loaded again only when the file was written again."""
        path = base / ROADMAP_FILE
        stat = path.stat()
        mark = (stat.st_mtime_ns, stat.st_size)
        if repo in self._loaded and self._loaded[repo][0] == mark:
            return self._loaded[repo][1]
        nodes = {node.id: node for node in load_graph(path).nodes()}
        cards = []
        for node in nodes.values():
            if node.meta.get("kind") != "change":
                continue
            name, tasks = node.id.removeprefix("change:"), node.meta.get("tasks", {"done": 0, "total": 0})
            column = stage(node.meta["state"], tasks)
            if column is None:
                continue
            why, proposal = None, nodes.get(f"doc:{name}/proposal")
            if proposal and column != "archived":
                try:
                    why = summary(_markdown(base.resolve(), proposal.meta["path"]) or "")
                except RoadmapError:  # a path that is not served; the card does without
                    pass
            cards.append({"repo": repo, "change": name, "stage": column, "tasks": tasks, "summary": why,
                          "archived_on": node.meta.get("archived_on")})
        self._loaded[repo] = (mark, cards)
        return cards

    def _chain(self, root: Path, change: str) -> Optional[list[dict[str, str]]]:
        """The change's artifacts as `openspec` reports them; None when it cannot say."""
        if not _NAME.fullmatch(change):
            return None
        try:
            done = subprocess.run([self.openspec, "status", "--change", change, "--json"], cwd=root, capture_output=True,
                                  text=True, timeout=STATUS_TIMEOUT)
            if done.returncode != 0:
                return None
            return [{"id": a["id"], "label": a["id"].replace("-", " ").replace("_", " ").capitalize(),
                     "state": ARTIFACT_STATES[a["status"]]} for a in json.loads(done.stdout)["artifacts"]]
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            return None

    def _with_chains(self, cards: list[dict[str, Any]], roots: dict[str, Path]) -> list[dict[str, Any]]:
        """The cards, those in Planning with their artifacts; asked again only when a file of the repo changed."""
        planning = [(c["repo"], c["change"]) for c in cards if c["stage"] == "planning"]
        marks = {repo: self.roadmaps.built_from(repo) for repo, _ in planning}
        missing = [key for key in planning if key not in self._chains or self._chains[key][0] != marks[key[0]]]
        with ThreadPoolExecutor(4) as pool:
            found = dict(zip(missing, pool.map(lambda key: self._chain(roots[key[0]], key[1]), missing)))
        self._chains = {key: (marks[key[0]], found[key] if key in found else self._chains[key][1]) for key in planning}
        return [{**c, "artifacts": self._chains[c["repo"], c["change"]][1] if c["stage"] == "planning" else None} for c in cards]

    def read(self) -> dict[str, Any]:
        """All repos' changes, after refreshing the roadmaps that are out of date. A repo in trouble is named under `problems`
        and does not keep the others from being shown. `stores` names each repo's checkout when there are several, for links."""
        with self._lock:
            stores = self.roadmaps.stores(max_age=REPOS_MAX_AGE)
            problems = self.roadmaps.refresh_stale(stores)
            cards: list[dict[str, Any]] = []
            for store in stores:
                repo, base = store["id"], Path(store["store"]) / "openspec"
                try:
                    cards += self._cards(repo, base)
                except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:  # a file anyone can edit
                    problems.setdefault(repo, f"its roadmap cannot be read: {e}")
            several = len({s["checkout"] for s in stores}) > 1
            return {"repos": len(stores), "stores": {s["id"]: s["checkout_name"] for s in stores} if several else {},
                    "stages": [{"id": key, "label": label} for key, label in STAGES.items()],
                    "changes": self._with_chains(cards, {s["id"]: Path(s["store"]) for s in stores}),
                    "problems": [{"repo": repo, "reason": reason} for repo, reason in sorted(problems.items())]}


def with_turns(board: dict[str, Any], turns: list[dict[str, Any]]) -> dict[str, Any]:
    """The board with each card's `agent` (running | waiting | None). A turn that has no card there is listed in `other_turns`."""
    marks: dict[tuple[str, Optional[str]], str] = {}
    for turn in turns:
        key = (turn["repo"], turn["change"])
        marks[key] = "waiting" if turn["waiting"] or marks.get(key) == "waiting" else "running"
    changes = [{**c, "agent": marks.get((c["repo"], c["change"])) if c["stage"] != "archived" else None} for c in board["changes"]]
    shown = {(c["repo"], c["change"]) for c in changes if c["agent"]}
    others = [{"repo": repo, "change": change, "agent": agent} for (repo, change), agent in marks.items() if (repo, change) not in shown]
    return {**board, "changes": changes, "other_turns": sorted(others, key=lambda t: (t["repo"], t["change"] or ""))}
