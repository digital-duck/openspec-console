"""The setup part of the Settings page: stores, their backup, and registering and moving repos.

A fragment, so that its forms and its polling do not rerun the page. Presentation only: every rule and refusal is the engine's.
"""

from pathlib import Path
from typing import Any, Callable, Optional

import streamlit as st

from openspec_ui.ui.client import ApiClient, ApiError
from openspec_ui.ui.shared import plain

POLL = 1.5  # seconds, only while a job runs
SOURCES = {"environment": "the engine's environment", "command": "the store command's own", "page": "added on this page"}


def _try(call: Callable[..., dict], *args: Any, **kw: Any) -> Optional[dict]:
    """The engine's answer, or None with the refusal shown."""
    try:
        return call(*args, **kw)
    except ApiError as e:
        st.error(e.message)
        return None


def _start(call: Callable[..., dict], *args: Any, **kw: Any) -> None:
    """Start a job. The page is drawn again once, because only a full run can turn the polling on."""
    if _try(call, *args, **kw):
        st.session_state.pop("setup_preview", None)
        st.rerun()


def _job(job: Optional[dict[str, Any]]) -> None:
    if not job:
        return
    if job["state"] == "running":
        st.info(f"{job['title']} ...", icon=":material/hourglass_top:")
        return
    if job["state"] == "failed":
        st.error(plain(job["message"], 4000), title=f"{job['title']}: not done")
        return
    st.success(plain(job["message"], 500))
    if job["warning"]:
        st.warning(plain(job["warning"], 1000))
    commit = (job["result"] or {}).get("commit") if job["kind"] == "register" else None
    if commit:
        st.caption("Nothing was committed. Commit the store first, then the repo:")
        st.code("\n".join(commit), language=None)
    push = (job["result"] or {}).get("push") if job["kind"] == "move" else None
    if push:
        st.caption("Both stores were committed. Push the target first, then the source:")
        st.code("\n".join(push), language=None)
    if job["output"]:
        with st.expander("Output"):
            st.code(job["output"], language=None)


def _store_forms(client: ApiClient, data: dict[str, Any], busy: bool) -> None:
    mine = [s for s in data["stores"] if not s["example"]]
    if not mine:
        st.info("Start here: a store is a folder with its own git history that holds the specs and changes of your repos.")
    with st.expander("Create a store" if not mine else "Add a store", expanded=not mine):
        with st.form("setup_create", border=False):
            name = st.text_input("New private store", value=data["default_name"], key="setup_name",
                                 help=f"A folder in {data['home']}. It stays on this machine until you back it up.")
            if st.form_submit_button("Create", type="primary" if not mine else "secondary", disabled=busy):
                _start(client.setup_store, name=name)
        with st.form("setup_connect", border=False):
            source = st.text_input("Or connect a store you already have", key="setup_source", placeholder="~/openspec/my-store or git@github.com:you/my-store.git")
            if st.form_submit_button("Connect", disabled=busy):
                _start(client.setup_store, source=source)


def _backups(client: ApiClient, backups: list[dict[str, Any]], job: Optional[dict[str, Any]], busy: bool) -> None:
    for n, b in enumerate(backups):
        if b["error"]:
            st.warning(plain(b["error"], 500), title=f"{b['name']}: cannot tell whether it is backed up")
            continue
        if b["backed_up"]:
            st.markdown(f":material/cloud_done: **{plain(b['name'])}** is backed up to {plain(b['remote'], 200)}")
            continue
        why = [*(["no remote"] if not b["remote"] else []), *([f"{len(b['uncommitted'])} uncommitted file(s)"] if b["uncommitted"] else []),
               *([f"{b['unpushed']} commit(s) not pushed"] if b["unpushed"] else [])]
        with st.expander(f":material/cloud_off: **{plain(b['name'])}** is not backed up: {', '.join(why)}"):
            if b["uncommitted"]:
                st.caption("Push commits these files first:")
                st.code("\n".join(b["uncommitted"][:50]) + ("\n..." if len(b["uncommitted"]) > 50 else ""), language=None)
            with st.form(f"setup_backup_{n}", border=False):
                remote = None
                if not b["remote"]:
                    remote = st.text_input("Git URL", key=f"setup_remote_{n}", placeholder="git@github.com:you/my-store.git",
                                           help="Create an empty private repo on GitHub first, without a README.")
                asked = bool(job and job["kind"] == "backup" and job["confirm"])
                allow = st.checkbox("Push although the repo is public, or may be", key=f"setup_public_{n}") if asked else False
                if st.form_submit_button("Push", disabled=busy):
                    _start(client.setup_backup, b["path"], remote, allow)


def _register(client: ApiClient, data: dict[str, Any], busy: bool) -> None:
    mine = {s["path"]: s["name"] for s in data["stores"] if not s["example"]}
    if not mine:
        return
    st.markdown("**Register a repo**")
    with st.form("setup_register"):
        c1,c2,c3 = st.columns([4, 2, 2], gap="small")
        with c1:
            source = st.text_input("Repo: a folder or a git URL", key="setup_repo", placeholder="~/projects/app or https://github.com/you/app",
                                   help="A folder: the agent works in it, one turn at a time. A URL: it is cloned, and each change gets its own folder and branch.")
        with c2:
            store = st.selectbox("Store", list(mine), index=0 if len(mine) == 1 else None, format_func=mine.get, key="setup_store",
                                 placeholder="Pick the store for its specs")
        with c3:
            repo_id = st.text_input("Id", key="setup_id", placeholder="the repo's name", help="Leave it empty to use the repo's name in lower case.")
        if st.form_submit_button("Preview", disabled=busy):
            st.session_state.pop("setup_preview", None)
            if not store:
                st.error("Pick a store.")
            elif found := _try(client.setup_preview, source, store, repo_id or None):
                st.session_state["setup_preview"] = found
    shown = st.session_state.get("setup_preview")
    if not shown:
        return
    st.code(shown["text"], language=None)
    if shown["clone"]:
        st.caption("What moves can be said only after the clone. Registering clones the repo and moves its local specs and changes into the store.")
    elif not shown["located_only"]:
        st.caption("Local specs and changes move into the store, and the repo's `openspec/config.yaml` is replaced by a pointer to it. Nothing is committed.")
    if st.button("Register", type="primary", key="setup_register_go", disabled=busy):
        _start(client.setup_register, shown["source"], shown["store"], shown["id"])


def _move(client: ApiClient, data: dict[str, Any], busy: bool) -> None:
    mine = {s["path"]: s["name"] for s in data["stores"] if not s["example"]}
    if len(mine) < 2:
        return
    try:
        repos = client.roadmap_repos(fresh=True)
    except ApiError:
        return
    if st.session_state.pop("move_done", False):  # a forced move is for that one move: set before the widgets exist
        st.session_state["move_force"] = False
        st.session_state.pop("move_preview", None)
    st.markdown("**Move a repo**")
    with st.container(border=True):
        c1,c2,c3,c4 = st.columns([3, 3, 3, 3], gap="small")
        with c1:
            source = st.selectbox("From store", list(mine), index=None, format_func=mine.get, key="move_source", placeholder="Pick the store the repo is in")
        with c2:
            here = [r["value"] for r in repos if source and Path(r["checkout"]).resolve() == Path(source).resolve()]
            repo = st.selectbox("Repo", here, index=None, key="move_repo", placeholder="Pick a repo" if here else "No repos in that store")
        with c3:
            targets = [p for p in mine if p != source]
            target = st.selectbox("To store", targets, index=None, format_func=mine.get, key="move_target", placeholder="Pick another store")
        with c4:
            force = st.toggle("Go on although the checks fail (--force)", key="move_force",
                              help="Into a public store the repo must be public and the store's files must pass an audit (credentials, home paths, personal "
                               "emails, private repos). This lets findings through and says so in both commit messages. It changes nothing for a private store.")
        if st.button("Preview", key="move_preview_go", disabled=busy or not (source and repo and target)):
            st.session_state.pop("move_preview", None)
            if found := _try(client.setup_move_preview, source, repo, target, force):
                st.session_state["move_preview"] = found
    shown = st.session_state.get("move_preview")
    if not shown:
        return
    if (shown["source"], shown["repo"], shown["target"], shown["force"]) != (source, repo, target, force):
        st.caption("The choices changed since the preview. Preview again.")
        return
    if command := shown.get("command"):                     # an engine started before this page sends none
        st.caption("Command that Move runs; add `--dry-run` after `move` to preview it in a terminal.")
        st.code(command, language="bash", wrap_lines=True)
    else:
        st.caption("Restart `openspec-console serve` to see the command here: the engine is older than this page.")
    st.code(shown["text"], language=None)
    if shown["blocked"]:
        st.warning("This move would not go ahead. Fix what is listed above, or turn on the force toggle and preview again.")
        return
    st.caption("The store's folder is copied to the target and archived in the source, and each store gets one commit. Nothing is pushed.")
    if st.button("Move", type="primary", key="move_go", disabled=busy):
        st.session_state["move_done"] = True
        _start(client.setup_move, shown["source"], shown["repo"], shown["target"], shown["force"])


def _extras(client: ApiClient, data: dict[str, Any], busy: bool) -> None:
    job = data["job"]
    listed = job["result"]["stores"] if job and job["kind"] == "examples" and job["state"] == "done" else None
    with st.expander("Optional extras", expanded=bool(listed)):
        st.caption("Not needed to work with your own repos.")
        if st.button("Get the example stores", key="setup_examples", disabled=busy, help=f"Clones {data['examples_url']}"):
            _start(client.setup_examples)
        if listed:
            picked = st.multiselect("Show these examples", [s["id"] for s in listed if s["state"] == "available"], key="setup_picked")
            if st.button("Show", key="setup_show", disabled=busy or not picked):
                _start(client.setup_examples, picked)
        if st.button("Get the Console's source code", key="setup_code", disabled=busy, help=f"Clones {data['source_url']} to {data['source_folder']}"):
            _start(client.setup_source)


def panel(client: ApiClient, backups: list[dict[str, Any]], was_running: Optional[str]) -> None:
    try:
        data = client.setup()
    except ApiError as e:
        st.error("The engine is older than this page. Restart `openspec-console serve` when no turn is running." if e.status == 404 else e.message)
        return
    job = data["job"]
    busy = bool(job and job["state"] == "running")
    if was_running and not busy:  # it ended while this polled: the rest of the page is out of date, and the polling can stop
        st.rerun()
    _job(job)
    if data["stores"]:
        st.dataframe([{"Store": s["name"] + (" (examples)" if s["example"] else ""), "Folder": s["path"], "From": SOURCES[s["source"]]}
                      for s in data["stores"]], hide_index=True, alt="The stores in use")
    _backups(client, backups, job, busy)
    _store_forms(client, data, busy)
    _register(client, data, busy)
    _move(client, data, busy)
    _extras(client, data, busy)


def render(client: ApiClient) -> None:
    st.subheader("Stores and repos", anchor="setup")
    try:
        job = client.setup()["job"]
        backups = client.setup_backups()
    except ApiError:
        job, backups = None, []  # the panel says what is wrong
    running = job["id"] if job and job["state"] == "running" else None
    st.fragment(run_every=POLL if running else None)(panel)(client, backups, running)
