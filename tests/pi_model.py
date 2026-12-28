"""A scripted OpenAI-compatible model, so that the real Pi can be driven without a model: one tool call per request, then text."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def serve(steps):
    """(server, what each request carried). The first turn of a session plays `steps` as tool calls [(name, arguments)]."""
    seen: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            messages = body["messages"]
            users = [m for m in messages if m["role"] == "user"]
            done = sum(m["role"] == "tool" for m in messages)
            seen.append({"users": [json.dumps(m["content"]) for m in users]})
            if len(users) == 1 and done < len(steps):
                name, arguments = steps[done]
                delta = {"tool_calls": [{"index": 0, "id": f"c{done}", "type": "function",
                                         "function": {"name": name, "arguments": json.dumps(arguments)}}]}
                why = "tool_calls"
            else:
                delta, why = {"content": "finished"}, "stop"
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            for chunk in ({"choices": [{"index": 0, "delta": {"role": "assistant", **delta}, "finish_reason": None}]},
                          {"choices": [{"index": 0, "delta": {}, "finish_reason": why}],
                           "usage": {"prompt_tokens": 9, "completion_tokens": 3, "total_tokens": 12}}):
                line = {"id": "x", "object": "chat.completion.chunk", "model": body["model"], **chunk}
                self.wfile.write(f"data: {json.dumps(line)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, seen


def configure(agent_dir, server):
    agent_dir.mkdir(parents=True, exist_ok=True)
    (agent_dir / "models.json").write_text(json.dumps({"providers": {"scripted": {
        "baseUrl": f"http://127.0.0.1:{server.server_address[1]}/v1", "api": "openai-completions", "apiKey": "none",
        "models": [{"id": "script-1"}]}}}))
