"""Settings page, in three sections picked in the sidebar: what is in force and where it comes from, how the app runs the agent,
and the stores and repos.

Presentation only: the choices offered, every rule and every refusal come from the engine (ApiClient). A choice applies from the
next turn; a running turn is not changed.
"""

from typing import Any, Optional

import streamlit as st

from openspec_ui.ui import setup_panel
from openspec_ui.ui.client import ApiClient, ApiError
from openspec_ui.ui.shared import LINK_STYLE, get_client, selected

SECTIONS = {"in-force": "In force", "agent": "Agent", "store": "Store & Repo"}
ICONS = {"in-force": ":material/tune:", "agent": ":material/smart_toy:", "store": ":material/database:"}
DEFAULT = "Default"
SOURCE = {"app": "your choice on this page", "environment": "the engine's environment", "default": "the default"}
NAMES = {"runner": "Runner", "model": "Model", "effort": "Effort", "max_turns": "Turns at once"}
UNSET = {"model": "not set, Claude Code decides", "effort": "not set, Claude Code decides"}
UNSET_PI = {"model": "not set, Pi decides", "effort": "not set, Pi decides"}


def shown(key: str, value: Any, runners: dict[str, str], pi: bool = False) -> str:
    if value is None:
        return (UNSET_PI if pi else UNSET).get(key, "-")
    return runners.get(value, str(value)) if key == "runner" else str(value)


def in_force(values: dict[str, Any], choices: dict[str, Any]) -> None:
    runners = {r["id"]: r["label"] for r in choices["runner"]}
    pi = values["runner"]["value"] == "pi"
    rows = {k: values["pi_model" if pi and k == "model" else k] for k in NAMES}
    st.dataframe([{"Setting": NAMES[k], "In force": shown(k, v["value"], runners, pi), "From": SOURCE[v["source"]]}
                  for k, v in rows.items()], hide_index=True, alt="What the next turn uses and where each value comes from")


def picker(label: str, key: str, options: list[Any], current: Optional[Any], format_func=str, help: Optional[str] = None) -> Any:
    """A selectbox with Default first; the engine's own choice is preselected. Returns None for Default."""
    st.session_state.setdefault(key, current if current in options else DEFAULT)
    picked = st.selectbox(label, [DEFAULT, *options], key=key, help=help,
                          format_func=lambda o: o if o == DEFAULT else format_func(o))
    return None if picked == DEFAULT else picked


def form(client: ApiClient, data: dict[str, Any]) -> None:
    choices, values = data["choices"], data["values"]
    chosen = {k: v["value"] if v["source"] == "app" else None for k, v in values.items()}
    runner_ids = [r["id"] for r in choices["runner"]]
    labels = {r["id"]: r["label"] + ("" if r["available"] else " (not installed)") for r in choices["runner"]}
    with st.form("settings_form", border=True):
        runner = picker("Runner", "settings_runner", runner_ids, chosen["runner"], labels.get,
                        "Claude Code through claude -p or the Claude Agent SDK (needs `pip install 'openspec-console[sdk]'`), "
                        "or the Pi coding agent.")
        model = picker("Model", "settings_model", choices["model"], chosen["model"],
                       help="Claude Code's names. Add others under `models:` in the settings file.")
        extra = {}
        if any(r["id"] == "pi" and r["available"] for r in choices["runner"]):
            offered = choices["pi_model"]
            if chosen["pi_model"] and chosen["pi_model"] not in offered:
                offered = [chosen["pi_model"], *offered]
            pi_model = picker("Pi model", "settings_pi_model", offered, chosen["pi_model"],
                              help="Used when the runner is Pi. Sign in with `pi auth login` or add models in Pi; "
                                   "`pi_key_providers:` in the settings file lets Pi use a provider's API key.")
            if pi_model != chosen["pi_model"]:
                extra["pi_model"] = pi_model
            if not choices["pi_model"]:
                st.caption("Pi has no model it can use yet.")
        effort = picker("Effort", "settings_effort", choices["effort"], chosen["effort"])
        limit = choices["max_turns"]
        turns = picker("Turns at once", "settings_max_turns", list(range(limit["min"], limit["max"] + 1)), chosen["max_turns"],
                       help="Most agent turns running at once across all repos.")
        saved = st.form_submit_button("Save", type="primary")
    st.caption("A choice applies from the next turn; a running turn is not changed. Default removes your choice.")
    if saved:
        try:
            client.save_settings(runner=runner, model=model, effort=effort, max_turns=turns, **extra)
            st.session_state["settings_saved"] = True
        except ApiError as e:
            st.session_state["settings_error"] = e.message
        st.rerun()


def evidence_form(client: ApiClient, data: dict[str, Any]) -> None:
    """The repos whose turns ask the agent for test evidence."""
    if "test_evidence" not in data:
        st.caption("Restart `openspec-console serve` to choose the repos audited for test evidence.")
        return
    try:
        repos = [r["value"] for r in client.roadmap_repos()]
    except ApiError as e:
        st.error(e.message, title="Cannot list repos")
        return
    chosen = data["test_evidence"]
    with st.form("evidence_form", border=True):
        st.session_state.setdefault("settings_test_evidence", chosen)
        picked = st.multiselect("Repos audited for test evidence", [*repos, *(r for r in chosen if r not in repos)],
                                key="settings_test_evidence",
                                help="In these repos each message asks the agent to link new spec scenarios with their tests and to "
                                     "report the gaps. Nothing is blocked.")
        saved = st.form_submit_button("Save", key="settings_evidence_save")
    if saved:
        try:
            client.save_settings(test_evidence=picked or None)
            st.session_state["settings_saved"] = True
        except ApiError as e:
            st.session_state["settings_error"] = e.message
        st.rerun()


def agents_table(agents: list[dict[str, Any]]) -> None:
    st.dataframe([{"Agent": a["name"], "Provider": a.get("provider", "-"), "Installed": "yes" if a["installed"] else "no", "Version": a["version"] or "-",
                   "Supported": "yes" if a["supported"] else "not supported yet"} for a in agents],
                 hide_index=True, alt="Known coding agents")


def store_table(store: dict[str, Any]) -> None:
    st.subheader("Repo store")
    added = [f"{folder} (added on this page)" for folder in store.get("added_dirs", [])]
    st.dataframe([{"Command": store["command"], "Version": store["version"] or "-",
                   "Checkout": ", ".join([*(store["store_dirs"] or ["the command's own"]), *added])}], hide_index=True, alt="The repo store command in force")
    st.caption("Set `OPENSPEC_UI_STORE_COMMAND` and `OPENSPEC_UI_STORE_DIR` in the shell that runs the engine, then restart it. "
               "The older `OPENSPEC_UI_GRAPH_STORE` still works for the command.")


def pick_section() -> str:
    """The section to show, with the links to all of them in the sidebar."""
    # a link to the current page leaves `?section=` out of the address after one run, so remember it and put it back
    asked = st.query_params.get("section") or st.session_state.get("settings_section")
    section = asked if asked in SECTIONS else next(iter(SECTIONS))
    st.session_state["settings_section"] = st.query_params["section"] = section
    with st.sidebar:
        st.subheader("Settings")
        for key, label in SECTIONS.items():
            st.page_link("settings_page.py", label=selected(label) if key == section else label, icon=ICONS[key],
                         query_params={"section": key}, width="stretch")
    return section


def show_in_force(data: dict[str, Any]) -> None:
    st.subheader("In force")
    st.caption("What the next turn uses. Change it under Agent.")
    in_force(data["values"], data["choices"])
    if data["sign_in"]["ok"]:
        st.caption("Pi is ready." if data["values"]["runner"]["value"] == "pi" else "Claude Code is signed in.")
    else:
        st.warning(data["sign_in"]["problem"])
    st.caption(f"Settings file: `{data['file']}`")
    store_table(data["store"])


def show_agent(client: ApiClient, data: dict[str, Any]) -> None:
    if st.session_state.pop("settings_saved", False):
        st.success("Saved. It applies from the next turn.")
    if message := st.session_state.pop("settings_error", None):
        st.error(message, title="Not saved")
    st.subheader("Agent")
    st.caption("How the app runs the agent. Permission requests and questions still wait for you; nothing here changes that.")
    form(client, data)
    evidence_form(client, data)
    st.caption(f"Extra model names go under `models:` in the settings file, `{data['file']}`.")
    st.subheader("Coding agents")
    agents_table(data["agents"])


def render() -> None:
    client = get_client()
    st.html(LINK_STYLE)
    section = pick_section()
    if section == "store":  # it needs none of the rest, which looks up the version of every agent
        setup_panel.render(client)
        return
    try:
        data = client.settings()
    except ApiError as e:
        st.error(e.message, title="Cannot read the settings")
        return
    if data["error"]:
        st.error(data["error"], title="The settings file cannot be used")
        st.caption("No turn starts until it is fixed. The file is left as it is.")
        return
    if section == "agent":
        show_agent(client, data)
    else:
        show_in_force(data)


render()
