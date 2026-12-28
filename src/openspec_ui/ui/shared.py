"""What the pages share. Importing a page module would run it, so it lives here."""

import os
import re

import streamlit as st

from openspec_ui.ui.client import ApiClient, ApiError

# Streamlit shades every link to the current page and cuts long labels off; these links all point here, so undo both.
# Only the picked one, marked by `selected()`, should stand out.
LINK_STYLE = """<style>
[data-testid="stPageLink"] a { background: transparent; }
[data-testid="stPageLink"] a:hover { text-decoration: underline; }
[data-testid="stPageLink"] a span, [data-testid="stPageLink"] a p {
    white-space: normal; overflow: visible; text-overflow: clip; overflow-wrap: anywhere; font-weight: 400; }
[data-testid="stPageLink"] a strong { font-weight: 700; }
/* four workflow buttons share one narrow row */
.st-key-actions button { padding-left: 0.2rem; padding-right: 0.2rem; }
.st-key-actions button p { white-space: nowrap; font-size: 0.85rem; }
/* Save exploration and Accept All share one narrow row */
.st-key-extras button { padding-left: 0.3rem; padding-right: 0.3rem; gap: 0; }
.st-key-extras button p, .st-key-extras label p { white-space: nowrap; font-size: 0.78rem; }
.st-key-extras label > div { min-width: 0; margin-right: 0; }
.st-key-extras button [data-testid="stIconMaterial"] { display: none; }  /* the popover's arrow: no room for it */
/* the three answers to a permission request share one row */
.st-key-answers button { padding-left: 0.2rem; padding-right: 0.2rem; }
.st-key-answers button p { white-space: nowrap; font-size: 0.8rem; }
/* main panel: side margins 30% narrower than Streamlit's 5rem (small screens keep its own 1rem) */
@media (min-width: 640px) {
  [data-testid="stMainBlockContainer"] { padding-left: 3.5rem; padding-right: 3.5rem; }
}
</style>"""


# The Console page on a phone. The server does not know the screen's width, so both variants are drawn and these rules pick.
# They lean on Streamlit's markup: look at the page at 390 px again after upgrading it. A keyed container's height and space
# belong to the wrapper around it, hence `div:has(> ...)`.
NARROW_STYLE = """<style>
@media (min-width: 640.02px) {
  .st-key-narrow_pick, .st-key-waiting_notice,
  div:has(> .st-key-narrow_pick), div:has(> .st-key-waiting_notice) { display: none !important; }
}
@media (max-width: 640px) {
  .st-key-roadmap_list, div:has(> .st-key-roadmap_list) { display: none !important; }
  /* wide content scrolls by itself, not the page */
  [data-testid="stMarkdownContainer"] table { display: block; max-width: 100%; overflow-x: auto; }
  [data-testid="stMarkdownContainer"] pre { max-width: 100%; overflow-x: auto; }
  /* the open chat takes the whole width */
  [data-testid="stSidebar"][data-collapsed="false"] { width: 100vw !important; min-width: 100vw !important; max-width: 100vw !important; }
  /* the box of the change's name holds a long name on several lines */
  .st-key-change_head, div:has(> .st-key-change_head) { height: auto !important; flex: 0 0 auto !important; }
  .st-key-change_head h3 { font-size: 1.15rem; overflow-wrap: anywhere; }
  .st-key-change_head [data-testid="stMarkdownContainer"] { margin-bottom: 0; }  /* Streamlit's negative margin clips it */
  /* a shorter transcript, so a waiting request is nearer the top */
  .st-key-chat_log, div:has(> .st-key-chat_log) { height: 240px !important; flex-basis: 240px !important; }
  /* the workflow buttons two to a row instead of one */
  .st-key-actions [data-testid="stHorizontalBlock"] { flex-direction: row; flex-wrap: wrap; }
  .st-key-actions [data-testid="stColumn"] { min-width: 0 !important; flex: 1 1 40% !important; }
  /* answers: tall enough to tap, apart enough not to hit the wrong one */
  .st-key-answers [data-testid="stHorizontalBlock"] { gap: 0.75rem; }
  .st-key-answers button { min-height: 2.75rem; }
}
</style>"""


def get_client() -> ApiClient:
    """The page's client. Tests seed `st.session_state['_client']`.

    A client kept from before `client.py` was edited lacks the new methods, so it is replaced by one of the class now loaded."""
    from openspec_ui.ui.client import ApiClient as Current  # looked up now: Streamlit reloads edited modules

    kept = st.session_state.get("_client")
    if kept is None:
        st.session_state["_client"] = Current(os.environ.get("OPENSPEC_UI_API_URL", "http://127.0.0.1:8001"))
    elif not isinstance(kept, Current):  # a subclass of the loaded class is fine
        st.session_state["_client"] = Current(kept.base_url, http=kept._http)
    return st.session_state["_client"]


def selected(label: str) -> str:
    return f":primary[**{label}**]"


def plain(text: str, limit: int = 60) -> str:
    """Text of an entry as one short line of a link, with nothing in it read as markdown."""
    line = " ".join(text.split())
    line = line[:limit] + ("..." if len(line) > limit else "")
    return re.sub(r"([\\`*_{}\[\]()#+\-!|:$~<>])", r"\\\1", line)


def store_name(client: ApiClient) -> str:
    """The store command's name for hint text, as the engine has it. The page makes up no rule: if it cannot ask, it says the default."""
    try:
        return client.roadmap_tool()["name"]
    except (ApiError, KeyError, TypeError):
        return "openspec-store"


def store_groups(repos: list[dict]) -> dict[str, str]:
    """The stores (checkouts) that hold the listed repos, in list order: {checkout path: folder name}. Grouped by path, not name."""
    found: dict[str, str] = {}
    for repo in repos:
        if repo.get("checkout"):
            found.setdefault(repo["checkout"], repo.get("checkout_name") or repo["checkout"])
    return found


def resolve_link(repos: list[dict], store: str | None, repo: str | None) -> tuple[str | None, bool]:
    """(the checkout of the repo a link names, whether the link named another store). The repo decides; the store is a hint.
    An unknown repo has no checkout."""
    mine = next((r for r in repos if r["value"] == repo), None)
    if not mine:
        return None, False
    return mine.get("checkout"), bool(store) and store != mine.get("checkout_name")


def store_params(repo: str) -> dict[str, str]:
    """The `store` part of a link to a repo: only when several stores are offered, so one store keeps today's addresses."""
    name = st.session_state.get("store_of", {}).get(repo)
    return {"store": name} if name else {}


def link_to_setup() -> None:
    """For a page that has no repo to show."""
    st.page_link("settings_page.py", label="Set up a store and register repos in **Settings**", icon=":material/settings:",
                 query_params={"section": "store"})
