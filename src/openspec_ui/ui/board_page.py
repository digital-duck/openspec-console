"""The board: every repo's changes in columns by how far each has come. A card's name opens its change in the Console.

Presentation only: stages, counts of tasks, summaries and marks come from the engine; this page filters, sorts and draws them.
It asks again every few seconds, which also refreshes the roadmap files that went out of date.
"""

from html import escape
from typing import Any

import streamlit as st

from openspec_ui.ui.client import ApiClient, ApiError
from openspec_ui.ui.shared import LINK_STYLE, get_client, link_to_setup, plain

CHECK_EVERY = 10  # seconds
ARCHIVED_SHOWN = 30
ALL = ""  # the choice of no repo in particular
ALL_STORES = "All"  # the choice of no store in particular
DEFAULT_STORE = "openspec-store"  # shown first when the board opens, if it is one of the stores
STAGE_ICON = {"planning": ":blue[:material/pending:]", "ready": ":gray[:material/radio_button_unchecked:]",
              "in_progress": ":orange[:material/contrast:]", "complete": ":green[:material/check_circle:]",
              "archived": ":gray[:material/archive:]"}
# the dot of a repo, in the pills (a Streamlit colour) and on its cards (the same as CSS)
DOTS = [("blue", "#1c83e1"), ("orange", "#ffa421"), ("green", "#21c354"), ("violet", "#803df5"), ("red", "#ff4b4b"), ("gray", "#808495")]
ARTIFACT_SIGN = {"written": "\u2713", "skipped": "\u2212", "next": "\u2192", "waiting": "\u2026"}
AGENT_TEXT = {"running": "agent running", "waiting": "waits for your answer"}
AGENT_ICON = {"running": "\u23F3", "waiting": "\u2753"}


def _progress(card: dict[str, Any]) -> float:
    return card["tasks"]["done"] / card["tasks"]["total"] if card["tasks"]["total"] else 0.0


def _name(card: dict[str, Any]) -> tuple[str, str]:
    return card["change"].lower(), card["repo"]


SORTS = {"Name A-Z": lambda cards: sorted(cards, key=_name),
         "Name Z-A": lambda cards: sorted(cards, key=_name, reverse=True),
         "Most done first": lambda cards: sorted(cards, key=lambda c: (-_progress(c), _name(c))),
         "Least done first": lambda cards: sorted(cards, key=lambda c: (_progress(c), _name(c)))}

STYLE = """<style>
/* the repo pills sit in a box coloured like st.info(), as on the Console page */
.st-key-board_repos { background: rgba(28, 131, 225, 0.1); border-radius: 0.5rem; padding: 1rem; margin-bottom: 0.5rem; }
[class*="st-key-board_card_"] { padding: 0.6rem 0.8rem; }
[class*="st-key-board_card_"] [data-testid="stPageLink"] a { padding: 0; min-height: 0; }
[class*="st-key-board_card_"] [data-testid="stPageLink"] p { font-size: 0.88rem; line-height: 1.3; }
.board-top { display: flex; align-items: center; gap: 0.4rem; font-size: 0.75rem; }
.board-top .repo { opacity: 0.75; overflow-wrap: anywhere; }
.board-dot { width: 0.45rem; height: 0.45rem; border-radius: 50%; flex: none; }
.board-agent { margin-left: auto; padding: 0 0.4rem; border-radius: 0.6rem; font-size: 0.7rem; font-weight: 600; white-space: nowrap;
  border: 1px solid #1c83e1; }
.board-agent.waiting { background: #ffa421; border-color: #ffa421; color: #1a1a1a; }
.board-why { font-size: 0.78rem; line-height: 1.35; opacity: 0.75; overflow-wrap: anywhere;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.board-tasks { display: flex; align-items: center; gap: 0.5rem; font-size: 0.72rem; margin-top: 0.4rem; white-space: nowrap; }
.board-bar { flex: 1; height: 4px; border-radius: 2px; background: rgba(128, 128, 128, 0.25); overflow: hidden; }
.board-bar i { display: block; height: 100%; background: #ffa421; }
.board-bar i.done { background: #21c354; }
.board-chain { display: flex; flex-wrap: wrap; gap: 0.3rem; font-size: 0.72rem; margin-top: 0.3rem; }
.board-chain span { padding: 0 0.35rem; border-radius: 0.25rem; }
.board-chain .written { background: rgba(128, 128, 128, 0.15); }
.board-chain .skipped { border: 1px dashed rgba(128, 128, 128, 0.6); text-decoration: line-through; }
.board-chain .next { border: 1px solid #1c83e1; background: rgba(28, 131, 225, 0.12); font-weight: 600; }
.board-chain .waiting { opacity: 0.65; padding: 0; }
@media (max-width: 640px) {  /* the columns are stacked: no scrolling inside each */
  div:has(> [class*="st-key-board_column_"]), [class*="st-key-board_column_"] { height: auto !important; flex: 0 0 auto !important; }
}
</style>"""


def _keep(key: str) -> None:
    """Streamlit forgets a widget's value when its options change or another page is shown; this keeps the user's choice."""
    if key not in st.session_state and f"{key}_kept" in st.session_state:
        st.session_state[key] = st.session_state[f"{key}_kept"]


def _store_choices(stores: dict[str, str]) -> list[str]:
    """The stores to pick from, the default first and All last; none when there is only one store (the engine then names none)."""
    names = sorted(set(stores.values()), key=lambda n: (n != DEFAULT_STORE, n))
    return [*names, ALL_STORES] if names else []


def _pick_store(choices: list[str]) -> str:
    """The store whose repos are shown. A choice that is gone, or none made yet, falls back to the default store, else All."""
    _keep("board_store")
    if st.session_state.get("board_store") not in choices:
        st.session_state["board_store"] = DEFAULT_STORE if DEFAULT_STORE in choices else ALL_STORES
    return st.session_state["board_store"]


def _clear(choices: list[str]) -> None:
    """The Clear button: no search, the first sort, the store the board opens on. The repo and the Archived switch stay."""
    st.session_state["board_q"] = ""
    st.session_state["board_sort"] = next(iter(SORTS))
    if choices:
        st.session_state["board_store"] = DEFAULT_STORE if DEFAULT_STORE in choices else ALL_STORES


def _filters(changes: list[dict[str, Any]], dots: dict[str, tuple[str, str]], choices: list[str]) -> tuple[str, str, str]:
    """The controls; returns the picked repo (or ALL), the search text and the sort. The repo pills are on the page, the rest in the
    sidebar, top to bottom: store, sort, search, Archived, Clear."""
    counts: dict[str, int] = {}
    for card in changes:
        counts[card["repo"]] = counts.get(card["repo"], 0) + 1
    for key in ("board_repo", "board_q", "board_sort"):
        _keep(key)
    if st.session_state.get("board_repo") not in counts:
        st.session_state["board_repo"] = ALL
    with st.container(key="board_repos"):
        repo = st.pills("Repo", [ALL, *sorted(counts)], key="board_repo", required=True, label_visibility="collapsed", wrap=True,
                        format_func=lambda r: f":{dots[r][0]}[\u25CF] {plain(r)} ({counts[r]})" if r else f"All ({len(changes)})")
    with st.sidebar:
        if choices:
            st.selectbox("Store", choices, key="board_store")
        sort = st.selectbox("Sort", list(SORTS), key="board_sort")
        q = st.text_input("Search changes", key="board_q", placeholder="Search changes", icon=":material/search:", label_visibility="collapsed")
        st.toggle("Archived", key="board_archived", help=f"Also list the newest {ARCHIVED_SHOWN} archived changes")
        st.button("Clear", key="board_clear", on_click=_clear, args=(choices,), help="Empty the search and put the store and the sort back")
    for key in ("board_repo", "board_q", "board_sort", "board_archived", *(["board_store"] if choices else [])):
        st.session_state[f"{key}_kept"] = st.session_state[key]
    return repo or ALL, (q or "").strip().casefold(), sort


def _matches(card: dict[str, Any], repo: str, q: str) -> bool:
    return repo in (ALL, card["repo"]) and (not q or any(q in (card[k] or "").casefold() for k in ("change", "repo", "summary")))


def _below_the_name(card: dict[str, Any]) -> str:
    """The rest of a card as HTML; everything that comes from a file is escaped."""
    parts = []
    if card["summary"]:
        parts.append(f'<div class="board-why" title="{escape(card["summary"])}">{escape(card["summary"])}</div>')
    if card["stage"] == "archived":
        parts.append(f'<div class="board-tasks">Archived {escape(card["archived_on"] or "")}</div>')
    elif card["artifacts"]:
        chips = "".join(f'<span class="{a["state"]}">{ARTIFACT_SIGN[a["state"]]} {escape(a["label"])}'
                        f'{" next" if a["state"] == "next" else ""}</span>' for a in card["artifacts"])
        parts.append(f'<div class="board-chain">{chips}</div>')
    elif card["tasks"]["total"]:
        done, total = card["tasks"]["done"], card["tasks"]["total"]
        parts.append(f'<div class="board-tasks"><div class="board-bar"><i class="{"done" if done == total else ""}" '
                     f'style="width: {100 * done / total:.0f}%"></i></div>{done}/{total} tasks</div>')
    return "".join(parts)


def _address(stores: dict[str, str], repo: str, change: Any) -> dict[str, str]:
    """The Console address of a change, or of the repo. It is complete, as the Console would write it: were a part added there,
    the browser's Back would lead to the shorter address and at once forward again."""
    store = {"store": stores[repo]} if repo in stores else {}
    return {**store, "repo": repo, **({"view": "changes", "item": change} if change else {"view": "milestones"})}


def _card(card: dict[str, Any], colour: str, address: dict[str, str]) -> None:
    with st.container(border=True, gap="xxsmall", key=f"board_card_{card['stage']}_{card['repo']}_{card['change']}_{card['archived_on'] or ''}"):
        agent = card["agent"] and f'<span class="board-agent {card["agent"]}">{AGENT_TEXT[card["agent"]]}</span>'
        st.html(f'<div class="board-top"><span class="board-dot" style="background: {colour}"></span>'
                f'<span class="repo">{escape(card["repo"])}</span>{agent or ""}</div>')
        st.page_link("console_page.py", label=f"**{plain(card['change'], 200)}**", query_params=address)
        if rest := _below_the_name(card):
            st.html(rest)


def _notes(data: dict[str, Any]) -> None:
    if data["problems"]:
        st.warning("\n".join(f"- **{plain(p['repo'])}**: {plain(p['reason'], 500)}" for p in data["problems"]),
                   title="Some repos could not be brought up to date")
    for turn in data["other_turns"]:
        name = turn["change"]
        st.page_link("console_page.py", query_params=_address(data["stores"], turn["repo"], name), icon=AGENT_ICON[turn["agent"]],
                     label=f"**{plain(turn['repo'])}**, {plain(name, 200) if name else 'no change selected'}: {AGENT_TEXT[turn['agent']]}")


def board(client: ApiClient) -> None:
    try:
        data = client.board()
    except ApiError as e:
        if e.status == 404:
            st.error("The engine is older than this page. Restart `openspec-console serve` when no turn is running.")
        else:
            st.error(e.message, title="Cannot show the board")
            if e.status:  # the engine answered: a store may be missing
                link_to_setup()
        return
    if data.get("repos") == 0:  # an older engine does not say
        st.info("No repo is registered yet.")
        link_to_setup()
        return
    _notes(data)
    _keep("board_archived")
    with_archived = st.session_state.get("board_archived", False)
    active = {c["repo"] for c in data["changes"] if c["stage"] != "archived"}  # they get their colours first, so fewer repeat
    ordered = [*sorted(active), *sorted({c["repo"] for c in data["changes"]} - active)]
    dots = {repo: DOTS[n % len(DOTS)] for n, repo in enumerate(ordered)}
    on_board = [c for c in data["changes"] if with_archived or c["stage"] != "archived"]
    choices = _store_choices(data["stores"])
    if choices and (store := _pick_store(choices)) != ALL_STORES:
        on_board = [c for c in on_board if data["stores"].get(c["repo"]) == store]
    repo, q, sort = _filters(on_board, dots, choices)
    cards = [c for c in on_board if _matches(c, repo, q)]
    if not cards:
        st.info("No change matches." if on_board else "No open changes in this store." if choices and store != ALL_STORES else "No open changes in any repo.")
        return
    stages = [*data["stages"], *([{"id": "archived", "label": "Archived"}] if with_archived else [])]
    for column, stage in zip(st.columns(len(stages), gap="small"), stages):
        mine = [c for c in cards if c["stage"] == stage["id"]]
        found = len(mine)
        if stage["id"] == "archived":  # by date whatever the sort, the newest first
            mine = sorted(sorted(mine, key=_name), key=lambda c: c["archived_on"] or "", reverse=True)[:ARCHIVED_SHOWN]
        else:
            mine = SORTS[sort](mine)
        with column:
            st.markdown(f"{STAGE_ICON.get(stage['id'], '')} **{stage['label']}** ({found})")
            if len(mine) < found:
                st.caption(f"{len(mine)} of {found} are shown")
            with st.container(height=650, border=False, gap="xsmall", key=f"board_column_{stage['id']}"):
                for card in mine:
                    _card(card, dots[card["repo"]][1], _address(data["stores"], card["repo"], card["change"]))


def render() -> None:
    st.html(LINK_STYLE)
    st.html(STYLE)
    st.fragment(run_every=CHECK_EVERY)(board)(get_client())


render()
