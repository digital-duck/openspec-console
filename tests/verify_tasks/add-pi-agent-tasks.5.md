# Verify Pi as an agent: tasks 5.2 to 5.5 of `add-pi-agent` (store `ui`)

About an hour. Steps 1 and 2 are once only. Use a repo whose content you are content to send to the model's provider: the conversation and every file Pi reads go there. Use a repo with a clean `git status`, so that whatever a turn changes is easy to see and undo.

## 1. Back up and migrate the database

In your clone of `openspec-ui`. Stop the Console first (both `serve` and `ui`).

```bash
python3 deploy/server/backup.py ~/openspec/backups/before-pi
openspec-console migrate
```

You should see: `backup: wrote ...`, then a migration without errors. In the Chat Log afterwards your earlier conversations are all there.

To go back, stop the Console and run `alembic downgrade 0004` from the clone; this drops only the new columns.

## 2. Task 5.2: give Pi a model

Add one line to `~/openspec/openspec-ui.settings.yaml` (create the file if there is none):

```yaml
pi_key_providers: [deepseek]     # or [openrouter]
```

Set a spending limit, or a small prepaid balance, on the provider's account. Then, in the shell that will run the engine:

```bash
[ -n "$DEEPSEEK_API_KEY" ] && echo "key is set"     # OPENROUTER_API_KEY for openrouter
pi --list-models deepseek                            # or a model name to search for
pi --model deepseek/deepseek-flash -p "Reply with the word ready."
openspec-console serve                               # and `openspec-console ui` in a second terminal
```

You should see: the models listed, and `ready`. In the Console, under **Settings, Agent**, choose Runner **Pi** and a **Pi model**, and **Save**. **In force** shows `Pi`, the model and `Pi is ready.`

- [ ] 5.2 done. Model used: ______

## 3. Task 5.3: one Pi turn

Pick your repo, press **New conversation**, leave **Accept All** off, and send:

> Read README.md and tell me its first heading. Create a file `pi-check.txt` containing the word `hello`. Then run `ls pi-check.txt`. Then ask me which of two colours I prefer.

| Expect | OK |
|---|---|
| The read and the file creation run without asking | [ ] |
| `ls pi-check.txt` waits; **Allow once** runs it | [ ] |
| The question appears with choices and waits; the agent uses your answer | [ ] |
| The Chat Log shows the message, the edit, the command, your answers, the model and token counts | [ ] |

Then turn **Accept All** on and send: `Remove pi-check.txt with rm.`

- [ ] It still waits and says why (`rm`). Allow it.

Finally send `/openspec-explore` with nothing else.

- [ ] Pi behaves as the skill describes (it asks or explores, and changes no files).

## 4. Task 5.4: switch a running conversation

Press **New conversation**.

1. Set the Runner to **Default** (`claude -p`). Send: `We are testing a hand-over. The code word is heron. Just acknowledge it.`
2. Set the Runner to **Pi**. Send: `What is the code word? Then create pi-check.txt containing it.`
3. Set the Runner back to **Default**. Send: `Which file did the other agent create, and what is in it?`

| Expect | OK |
|---|---|
| Step 2: a notice says that Pi was sent the earlier entries, and Pi answers `heron` | [ ] |
| Step 3: a notice says that Claude Code was sent the entries since its last turn, and it names `pi-check.txt` | [ ] |

Delete `pi-check.txt`.

## 5. Task 5.5: compare the agents

Choose one real question about the repo, and ask it the same way each time:

> /openspec-explore QUESTION

For each agent or model: set it in Settings, press **New conversation** (otherwise the second one is told what the first one said), send, and answer its questions alike. Explore changes no files, so the runs start from the same state.

Take time and token counts from each turn's header in the Chat Log. Then write the results into `openspec/changes/add-pi-agent/evaluation.md` in the `ui` store:

```markdown
# Claude Code and Pi on one exploration

Question: ...   Repo and commit: ...   Date: ...

| Agent and model | Followed the skill | Quality (1-5) | Turns | Time | Input / output / cache tokens | Cost | Notes |
|---|---|---|---|---|---|---|---|
| claude, ... | | | | | | | |
| pi, deepseek/... | | | | | | | |

Verdict: good enough as a backup? For which work?
```

Token counts of different providers are not strictly comparable (they count cached input differently). Take cost from the provider's account page; the Console does not record it.

- [ ] 5.5 done

## When something fails

| You see | Likely reason |
|---|---|
| `Pi has no model it can use` | The key is not in the engine's shell, or `pi_key_providers` does not name its provider |
| `Pi did not load the Console's permission check` | Pi's version changed; note `pi --version`. Nothing was sent to the model |
| An error about a missing column | The database is not migrated (step 1) |
| Pi ignores a skill | Note which model; try a stronger one before blaming Pi |

To check the Pi integration without a model or cost: `OPENSPEC_UI_INTEGRATION=1 pytest tests/test_pi_runner.py`.

When all four are done, tick 5.2 to 5.5 in the change's `tasks.md`, or ask the agent to, and archive with `/openspec-archive-change add-pi-agent`.
