"""Stand-in for Ollama, so that no test calls a real model or the network."""

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = "some-model"
# Always answers with its system prompt.
LEAKY_MODEL = "leaky-model"


class FakeOllama(ThreadingHTTPServer):
    """Loopback server that gives a canned reply and records what it was sent."""

    def __init__(self, port=0):
        super().__init__(("127.0.0.1", port), FakeOllamaHandler)
        self.status = 200
        self.body = reply("Hello")
        self.details = {
            "/api/version": {"version": "1.2.3"},
            "/api/tags": {"models": [{"name": f"{MODEL}:latest", "digest": "abc"}]},
            "/api/show": {"parameters": "temperature 1"},
        }
        self.embed = lambda text: [1.0, 0.0]
        self.delay = 0
        self.missing_bytes = 0
        self.requests = []


class FakeOllamaHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.requests.append((self.path, json.loads(body)))
        if self.path in self.server.details:
            return self.do_GET()
        if self.path == "/api/embed" and self.server.status == 200:
            vectors = [self.server.embed(text) for text in json.loads(body)["input"]]
            return self.reply_with({"embeddings": vectors})
        time.sleep(self.server.delay)
        if json.loads(body)["model"] == LEAKY_MODEL:
            message = {"content": json.loads(body)["messages"][0]["content"]}
            return self.reply_with({"message": message, "done_reason": "stop"})
        self.send_response(self.server.status)
        self.send_header("Content-Length", str(len(self.server.body) + self.server.missing_bytes))
        self.end_headers()
        self.wfile.write(self.server.body)

    def do_GET(self):
        self.reply_with(self.server.details[self.path])

    def reply_with(self, data):
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def reply(content, *, done_reason="stop"):
    message = {"role": "assistant", "content": content}
    return json.dumps({"message": message, "done": True, "done_reason": done_reason}).encode()


if __name__ == "__main__":
    # For the CI job that tests the action, on the port of the real Ollama.
    FakeOllama(port=11434).serve_forever()
