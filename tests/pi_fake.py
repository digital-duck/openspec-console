"""A stand-in for `pi --mode rpc` that plays a script, following Pi 1.12.0's records.

Steps: {"say": text}, {"tool": name, "input": {...}} (put to the extension unless it only reads), {"fail": reason},
{"retry": reason} (an error that a later message recovers from), {"hang": true}, {"env": NAME}. The script's options:
`no_gate`, `missing` (the session to resume is unknown), `skills`, `models`. A tool that runs is noted in `ran`.
"""
import json
import sys

PI = r'''#!{python}
import json, os, sys, time
base = {base!r}
script = json.load(open(base + "/pi.json"))
argv = sys.argv[1:]
if argv == ["--version"]:
    print("1.12.0"); sys.exit()
if argv == ["--list-models"]:
    print("provider  model  context")
    for m in script.get("models", ["ollama/qwen3"]):
        print(m.replace("/", "  ", 1) + "  32K")
    sys.exit()
call = {{"argv": argv, "cwd": os.getcwd(), "env": dict(os.environ)}}
def note(): json.dump(call, open(base + "/pi_call.json", "w"))
note()
if script.get("missing") and "--session" in argv:
    print("No session found matching '" + argv[argv.index("--session") + 1] + "'", file=sys.stderr); sys.exit(1)
session = argv[argv.index("--session") + 1] if "--session" in argv else "pi-1"
def out(obj): print(json.dumps(obj), flush=True)
def read():
    line = sys.stdin.readline()
    if not line: sys.exit()
    return json.loads(line)
def reply(cmd, data=None): out({{"id": cmd["id"], "type": "response", "command": cmd["type"], "success": True, "data": data or {{}}}})
def message(text, **more):
    out({{"type": "message_end", "message": {{"role": "assistant", "provider": "ollama", "model": "qwen3",
         "content": [{{"type": "text", "text": text}}] if text else [], "usage": {{"input": 5, "output": 2, "cacheRead": 1, "cacheWrite": 0}},
         "stopReason": "stop", **more}}}})
while True:
    cmd = read()
    if cmd["type"] == "get_commands":
        names = [] if script.get("no_gate") else ["openspec-console-gate"]
        reply(cmd, {{"commands": [{{"name": n}} for n in names + ["skill:" + s for s in script.get("skills", [])]]}})
    elif cmd["type"] == "get_state":
        reply(cmd, {{"sessionId": session}})
    elif cmd["type"] == "prompt":
        call["prompt"] = cmd["message"]; note()
        reply(cmd, {{"disposition": "started"}})
        break
n = 0
for step in script["steps"]:
    if "say" in step:
        message(step["say"])
    elif "env" in step:
        message(step["env"] + "=" + os.environ.get(step["env"], ""))
    elif "fail" in step:
        message("", stopReason="error", errorMessage=step["fail"])
    elif "retry" in step:
        message("", stopReason="error", errorMessage=step["retry"])
        out({{"type": "auto_retry_end", "success": True, "attempt": 2}})
    elif "hang" in step:
        time.sleep(60)
    elif "tool" in step:
        name, inp = step["tool"], step["input"]
        allowed = name in ("read", "grep", "find", "ls")
        if name != "AskUserQuestion":
            out({{"type": "tool_execution_start", "toolName": name, "args": inp}})
        if not allowed:
            n += 1
            out({{"type": "extension_ui_request", "id": "ui-%d" % n, "method": "input", "title": "openspec-console",
                 "placeholder": json.dumps({{"tool": name, "input": inp}})}})
            answer = read()
            assert answer["id"] == "ui-%d" % n
            got = json.loads(answer["value"])
            allowed = got.get("allow") is True
        if allowed:
            with open(base + "/ran", "a") as f:
                f.write(json.dumps([name, got.get("input") if name == "AskUserQuestion" else inp]) + "\n")
out({{"type": "agent_settled"}})
sys.stdin.read()
'''


def pi_command(base):
    path = base / "pi"
    path.write_text(PI.format(python=sys.executable, base=str(base)))
    path.chmod(0o755)
    return str(path)


def write_script(base, steps, **options):
    (base / "pi.json").write_text(json.dumps({"steps": steps, **options}))


def call(base):
    return json.loads((base / "pi_call.json").read_text())


def ran(base):
    f = base / "ran"
    return [json.loads(line) for line in f.read_text().splitlines()] if f.exists() else []
