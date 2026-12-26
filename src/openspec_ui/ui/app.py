"""Entry point of the pages: `openspec-console ui` (or `streamlit run` on this file). The board of all repos opens first, then
the Console, the Chat Log and Settings."""

from pathlib import Path

import streamlit as st

HERE = Path(__file__).parent

st.set_page_config(page_title="OpenSpec Console", page_icon=":material/terminal:", layout="wide")
board = st.Page(HERE / "board_page.py", title="OpenSpec", icon=":material/view_kanban:", default=True)
console = st.Page(HERE / "console_page.py", title="Console", icon=":material/terminal:")
page = st.navigation([
    board,
    console,
    st.Page(HERE / "chat_log_page.py", title="Chat Log", icon=":material/history:"),
    st.Page(HERE / "settings_page.py", title="Settings", icon=":material/settings:"),
], position="sidebar")
if page == board and "repo" in st.query_params:  # a bookmark from when the Console was the first page; the board never names a repo
    st.switch_page(console, query_params=st.query_params.to_dict())
page.run()
