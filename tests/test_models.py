"""Checks what is really sent to each provider, against a local server."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from src.agent.executor import NextStep
from src.agent.importance import ImportanceRatingResponse
from src.agent.plans import LLMPlanResponse
from src.agent.react import LLMReactionResponse
from src.agent.reflection import ReflectionQuestions, ReflectionResponse
from src.tools.wait import HasHappenedLLMResponse
from src.trading.research import NewsReading, ResearchVerdict
from src.utils.models import AnthropicBackend, OpenAIBackend

SCHEMAS = [
    NextStep,
    ImportanceRatingResponse,
    LLMPlanResponse,
    LLMReactionResponse,
    ReflectionQuestions,
    ReflectionResponse,
    HasHappenedLLMResponse,
    NewsReading,
    ResearchVerdict,
]


@pytest.fixture
def server(monkeypatch):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        reply_text = '{"rating": 7}'
        stop_reason = "end_turn"

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            requests.append((self.path, body))
            usage = {"input_tokens": 1, "output_tokens": 1}
            if "messages" in self.path:
                reply = {
                    "id": "msg_1",
                    "type": "message",
                    "role": "assistant",
                    "model": body["model"],
                    "content": [{"type": "text", "text": self.reply_text}],
                    "stop_reason": self.stop_reason,
                    "stop_sequence": None,
                    "usage": usage,
                }
            else:
                text = {"type": "output_text", "text": self.reply_text}
                reply = {
                    "id": "resp_1",
                    "object": "response",
                    "created_at": 0,
                    "model": body["model"],
                    "status": "completed",
                    "output": [
                        {
                            "id": "m",
                            "type": "message",
                            "role": "assistant",
                            "status": "completed",
                            "content": [{**text, "annotations": []}],
                        }
                    ],
                    "parallel_tool_calls": True,
                    "tool_choice": "auto",
                    "tools": [],
                }
            data = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_port}"
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("OPENAI_BASE_URL", f"{url}/v1")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", url)
    yield Handler, requests
    httpd.shutdown()
    httpd.server_close()


@pytest.mark.parametrize(
    "backend, model",
    [(OpenAIBackend, "gpt-6.2-sol"), (AnthropicBackend, "claude-opus-5-6")],
)
async def test_round_trip(server, backend, model):
    handler, requests = server
    client = backend()
    parsed = await client.parse(model, "rate it", ImportanceRatingResponse, "low")
    assert parsed.rating == 7
    assert await client.complete(model, "say it", "low") == '{"rating": 7}'
    for _, body in requests:
        assert body["model"] == model
        assert "temperature" not in body


async def test_every_schema_is_strict_for_both_providers(server):
    _, requests = server
    for schema in SCHEMAS:
        for backend in (OpenAIBackend, AnthropicBackend):
            try:
                await backend().parse("m", "p", schema, "low")
            except ValueError:
                pass  # the canned reply doesn't fit every schema

    assert len(requests) == 2 * len(SCHEMAS)

    def check(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            for value in node.values():
                check(value)
        elif isinstance(node, list):
            for value in node:
                check(value)

    for path, body in requests:
        if "responses" in path:
            assert body["text"]["format"]["strict"] is True
            check(body["text"]["format"]["schema"])
        else:
            assert body["output_config"]["format"]["type"] == "json_schema"


async def test_declined_claude_reply_is_not_used(server):
    handler, _ = server
    handler.stop_reason = "refusal"
    client = AnthropicBackend()
    reply = await client.parse("claude-opus-5-6", "p", ImportanceRatingResponse, "low")
    assert reply is None
    assert await client.complete("claude-opus-5-6", "p", "low") == ""
