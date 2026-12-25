"""The chat with any OpenAI-compatible AI, against a fake chat-completions server."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from mcpdj.chat import ChatAgent, ChatSettings
from mcpdj.tools import DJTools


class FakeAI(BaseHTTPRequestHandler):
    requests: list = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeAI.requests.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        if self.headers.get("Authorization") == "Bearer mala":
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"error": {"message": "invalid key"}}')
            return
        last = body["messages"][-1]
        if last["role"] == "user":  # first round: ask for a tool
            msg = {"role": "assistant", "content": None, "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "dj_status", "arguments": "{}"}}]}
        else:                       # tool result came back: answer
            msg = {"role": "assistant", "content": "Todo listo en cabina."}
        out = json.dumps({"choices": [{"message": msg}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


@pytest.fixture
def fake_ai():
    FakeAI.requests = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeAI)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1"
    srv.shutdown()


def test_tool_round_trip(sim_app, fake_ai):
    agent = ChatAgent(DJTools(sim_app))
    st = ChatSettings(provider="openai", model="modelo-x", base_url=fake_ai, api_key="k")
    r = agent.ask("s", "¿cómo va?", st)
    assert r["reply"] == "Todo listo en cabina."
    assert r["tools"] and r["tools"][0].startswith("dj_status")
    first = FakeAI.requests[0]
    assert first["path"] == "/v1/chat/completions" and first["auth"] == "Bearer k"
    assert first["body"]["model"] == "modelo-x"
    assert first["body"]["messages"][0]["role"] == "system"
    assert any(t["function"]["name"] == "dj_load" for t in first["body"]["tools"])
    assert FakeAI.requests[1]["body"]["messages"][-1]["role"] == "tool"


def test_bad_key_keeps_history_clean(sim_app, fake_ai):
    agent = ChatAgent(DJTools(sim_app))
    st = ChatSettings(provider="gemini", model="m", base_url=fake_ai, api_key="mala")
    r = agent.ask("s", "hola", st)
    assert "API key" in r["reply"] and "Google Gemini" in r["reply"]
    assert [m["role"] for m in agent.session("s").history] == ["system"]


def test_missing_key_and_model(sim_app, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    agent = ChatAgent(DJTools(sim_app))
    assert "modelo" in agent.ask("s", "hola", ChatSettings(provider="groq"))["reply"]
    assert "GROQ_API_KEY" in agent.ask("s", "hola", ChatSettings(provider="groq", model="m"))["reply"]


def test_env_key_and_local_alias(sim_app, fake_ai, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "desde-env")
    agent = ChatAgent(DJTools(sim_app))
    agent.ask("a", "hola", ChatSettings(provider="openrouter", model="m", base_url=fake_ai))
    assert FakeAI.requests[0]["auth"] == "Bearer desde-env"
    FakeAI.requests.clear()
    r = agent.ask("b", "hola", ChatSettings(provider="local", base_url=fake_ai))  # old name = Ollama
    assert r["reply"] == "Todo listo en cabina."
    assert FakeAI.requests[0]["body"]["model"] == "qwen2.5:7b" and FakeAI.requests[0]["auth"] is None


def test_custom_never_reads_other_keys(sim_app, fake_ai, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "secreta")
    agent = ChatAgent(DJTools(sim_app))
    agent.ask("s", "hola", ChatSettings(provider="custom", model="m", base_url=fake_ai))
    assert FakeAI.requests[0]["auth"] is None


def test_switching_provider_family_resets_history(sim_app, fake_ai):
    agent = ChatAgent(DJTools(sim_app))
    s = agent.session("s")
    s.family, s.history = "anthropic", [{"role": "user", "content": [{"type": "tool_result"}]}]
    agent.ask("s", "hola", ChatSettings(provider="openai", model="m", base_url=fake_ai, api_key="k"))
    assert FakeAI.requests[0]["body"]["messages"][0]["role"] == "system"
    assert len(FakeAI.requests[0]["body"]["messages"]) == 2
