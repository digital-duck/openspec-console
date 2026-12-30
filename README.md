# OpenSpec-Console

A local web console over [OpenSpec](https://github.com/Fission-AI/OpenSpec) for working with Claude Code over many repositories. It puts a repo's roadmap, specs and changes beside a chat with the agent, so you can read what was agreed, send the next workflow step and answer permission requests in one place. OpenSpec is the contract layer between AI agent and engineer.

Status: for one user, on your own computer or on your own server reached through a private network. It has no login: never publish it to the internet. Version 0.1.0 is on [PyPI](https://pypi.org/project/openspec-console/): `pip install openspec-console`.

> **Use it with [openspec-store](https://github.com/digital-duck/openspec-store).** The stores (specs and changes, one per repo, kept outside the code repos) are managed by `openspec-store`; this Console reads and writes them through that command, so the two are used together. It is a dependency: installing the Console installs `openspec-store`.

- **Records:** the chat's messages, the agent's actions, your permission answers, and each turn's time and token counts. The **Chat Log** page reads it back.
- **Does not:** require approval of a proposal or design; no workflow step blocks another.
- **Security, hand-off and review:** a change may hold `security.md`, its risks scored before the tasks are written, `verify.md`, what the agent asks you to check, which you **Sign off**, and `review.md`, a review before release. None is required, and each has its own tab when present. They come with the `spec-driven-verify` schema; see [Security, verify and review](docs/DEV/console-design.md#security-verify-and-review).

![OpenSpec Console: repo controls, workflow buttons and the chat with Claude Code on the left, a change's task list on the right](https://raw.githubusercontent.com/digital-duck/openspec-console/main/docs/images/screenshots/2-Console-Tasks.png)


![OpenSpec Dashboard](https://raw.githubusercontent.com/digital-duck/openspec-console/main/docs/images/screenshots/1-Dashboard.png)


## Quick start

Requirements: Python 3.10+, git, and the `openspec` and `claude` commands (signed in). The Console runs the **`openspec-store`** command to list repos and write roadmaps; it is a dependency, so installing the Console installs it.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install openspec-console
openspec-console migrate                  # once, and after an upgrade: creates or updates the database
openspec-console serve                    # terminal 1: the engine
openspec-console ui                       # terminal 2, then open http://127.0.0.1:8501
```

Then, on the **Settings** page under **Store & Repo**, create a store for your specs (a private git folder, `~/openspec/my-store` by default), and register your repos into it, each by folder or git URL. Create an empty private GitHub repo and paste its URL there to back the store up. On the command line the same is `openspec-store setup`, `openspec-store register ~/some/repo --store ~/openspec/my-store` and `openspec-store backup`.

Only registered repos can be picked. One with no code folder recorded (`openspec-store locations` shows which) can be browsed, but its chat is off. `openspec-console serve --demo` runs a scripted chat with no API calls, to look at the pages without signing in. After an upgrade, `serve` stops and tells you to run `openspec-console migrate` when the database schema is older; it never migrates by itself.

The command, the PyPI package and the repo are called **`openspec-console`**; the Python package is `openspec_ui`. Another project, [`openspec-ui`](https://pypi.org/project/openspec-ui/) on PyPI (not this one), also uses the Python package name `openspec_ui`: install the two in separate virtual environments.

Names you will meet: the **command, PyPI package and GitHub repo** are `openspec-console`. The **Python package** (`openspec_ui`), the **environment variables** (`OPENSPEC_UI_*`), and the **default database and settings files** (`~/openspec/data/openspec-ui/openspec-ui.sqlite3`, `~/openspec/openspec-ui.settings.yaml`) keep the older name `ui`; they work as written. A repo's **store id** is its `store:` line in `openspec/config.yaml` if it has one, else its folder name in lower case (change it with `openspec-store register <folder> --id <id>`). This repo's own line is `store: ui`, so a clone registers as `ui` whatever its folder is called.

## Development

```bash
git clone git@github.com:digital-duck/openspec-console.git && cd openspec-console
python3 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'     # editable, with the tests
alembic upgrade head        # from the clone; the same migrations as `openspec-console migrate`
pytest
```

## Pages

- **OpenSpec** (opens first): a board of every registered repo's changes in four columns, Planning, Ready to apply, In progress and Complete, with task progress and a mark where the agent is running or waits for you. Filter by repo on the page, and by store (with several, `openspec-store` first), search, sort, or list the archived ones in the sidebar; a card's name opens the change in the Console.
- **Console:** pick a **Store** (when stores live in more than one checkout), then a **Repo**. Views: **Milestones**, **Specs**, **Changes**, **Decisions**. The sidebar chat runs Claude Code in your own checkout; **Explore**, **Design**, **Apply** and **Archive** buttons are short-hand openspec commands sent to agent.
- **Chat Log:** every recorded conversation, filterable by store, repo, change and date, with search. Read-only.
- **Settings:** three sections in the sidebar. **In force:** the runner, model, effort and turn limit, the store command and checkouts. **Agent:** change them, and see the coding agents found. **Store & Repo:** create or connect a store, back it up, register repos, and move a repo from one of your stores to another (with `openspec-store move`; a toggle passes `--force`).

Console addresses can be bookmarked: `/console_page?store=openspec-store&repo=zinet&view=specs&item=...` (`store` is optional). Older ones without `console_page` still work.

## Configuration

Environment variables, all optional, in the shell that runs the engine:

| Variable | Default | Meaning |
|---|---|---|
| `OPENSPEC_UI_STORE_COMMAND` | `openspec-store` | The store command: from `PATH`, else beside the Python that runs the engine. `graph-store` still works if installed |
| `OPENSPEC_UI_STORE_DIR` | unset | Checkouts of repo stores the command reads, besides those added on the Settings page. Several: separate with `:` (`;` on Windows), e.g. `~/openspec/graph-store:~/openspec/openspec-store` |
| `OPENSPEC_UI_DATABASE_URL` | `sqlite:///~/openspec/data/openspec-ui/openspec-ui.sqlite3` | Storage backend |
| `OPENSPEC_UI_RUNNER` | `cli` | `cli` (`claude -p`), `sdk` (Claude Agent SDK, `pip install -e '.[sdk]'`) or `pi` (the Pi coding agent) |
| `OPENSPEC_UI_MAX_TURNS` | `3` | Most agent turns at once, 1 or more |
| `OPENSPEC_UI_WORKTREE_DIR` | `~/openspec/worktree` | Where repos registered by URL are cloned |
| `OPENSPEC_UI_SETTINGS_FILE` | `~/openspec/openspec-ui.settings.yaml` | Where the Settings page keeps your choices |
| `OPENSPEC_UI_BIND_HOST`, `OPENSPEC_UI_BIND_PORT`, `OPENSPEC_UI_API_URL` | `127.0.0.1`, `8001`, from host and port | Where the engine listens and the page finds it. The host must be loopback (`127.0.0.1`, `localhost`, `::1`); since the version after 0.1.0 `serve` refuses any other |
| `OPENSPEC_UI_USER_ID`, `OPENSPEC_UI_WORKSPACE_ID` | `local`, `default` | Stored on every record. An approval names the user id when set, else git's `user.name` |

## Good to know

- The agent works **in your checkout**, using your Claude Code settings, subscription sign-in and `CLAUDE.md`. Git is your undo.
- Anything your settings do not allow waits for you: **Allow once**, **Allow session** or **Deny**. **Accept All** answers yes to permission requests but still stops at calls that look destructive (it reads the command's text, so it can miss things). **Sync Now**, beside it, answers one question ahead of time: Archive syncs the change's specs without asking, for a ticked batch too. Turn on both for a hands-off archive.
- **Pi** can run instead of Claude Code, for example with a local model or when Claude is at its limit. Its commands and anything beyond edits in the repo and store wait for you, no API key reaches it unless you allow the provider, and a conversation can move between the two. See [Pi as a second agent](https://github.com/digital-duck/openspec-console/blob/main/docs/DEV/console-design.md#pi-as-a-second-agent).
- The database holds your messages, the agent's replies and the commands and files it used. Keep it private and out of git. Hidden reasoning and command output are not recorded.
- Two tabs, or two instances on different ports, can share one database; they show the same conversations. The database runs in SQLite WAL mode, so `-wal` and `-shm` files sit beside it while it is open: keep the folder on a local disk, and stop the Console before copying the database.
- The Console has no git buttons; commit and push yourself, or ask the agent.

## Tests

```bash
pytest                                     # needs '.[dev]'
OPENSPEC_UI_REGRESSION=1 pytest -m regression   # real tool and checkouts, with the public `zinet` store; read-only
```

## Publish (from graph-store to openspec-store)

```bash
openspec-store publish graflang --check      # checks only, changes nothing
openspec-store publish graflang --dry-run    # checks and lists every step, changes nothing
openspec-store publish graflang              # does it
```

## More

[openspec-store](https://github.com/digital-duck/openspec-store): the companion tool that creates, registers and publishes the stores this Console shows (`register`, `publish`, `locations`, `roadmap`, the search page, the Claude Code skill).

[docs/DEV/console-design.md](https://github.com/digital-duck/openspec-console/blob/main/docs/DEV/console-design.md): the design, and section 14 "Operating reference" with the details: store command and checkouts, limits on running turns, the Settings file, the database, the chat and Apply queues, worktrees for repos cloned from a URL, and decisions.

[deploy/server/](https://github.com/digital-duck/openspec-console/tree/main/deploy/server): service files and backup scripts to run the Console on a small server of your own, reached only through a private network. To follow and answer the agent from your phone, see "From a phone" in [console-design.md](https://github.com/digital-duck/openspec-console/blob/main/docs/DEV/console-design.md#from-a-phone).

## Related projects

- [ToruAI/openspec-ui](https://github.com/ToruAI/openspec-ui): another UI for OpenSpec, listed here for comparison. It is a separate project, not affiliated with this one.
