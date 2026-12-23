"""Local models through an OpenAI-compatible chat endpoint (Ollama, LM Studio, llama.cpp server).

Default base URL is Ollama's: http://127.0.0.1:11434/v1  (model e.g. "qwen2.5:7b" or "llama3.1").
Pick a model that supports tool calling.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from .tools import SPECS


def _post(url: str, body: dict, key: str = "", timeout: float = 120) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": f"Bearer {key}"} if key else {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def ask_local(tools, s, text: str, st, system: str) -> dict:
    base = (st.base_url or "http://127.0.0.1:11434/v1").rstrip("/")
    model = st.model or "qwen2.5:7b"
    fns = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                             "parameters": t["parameters"]}} for t in SPECS]
    if not s.history:
        s.history.append({"role": "system", "content": system})
    s.history.append({"role": "user", "content": text})
    used: list[str] = []
    for _ in range(8):
        try:
            data = _post(f"{base}/chat/completions", {"model": model, "messages": s.history, "tools": fns,
                                                      "temperature": 0.4}, st.api_key)
        except urllib.error.URLError as e:
            s.history.pop()
            return {"reply": f"No pude hablar con el modelo local en {base}: {e}", "tools": used}
        msg = data["choices"][0]["message"]
        calls = msg.get("tool_calls") or []
        s.history.append({k: v for k, v in msg.items() if k in ("role", "content", "tool_calls")})
        if not calls:
            return {"reply": (msg.get("content") or "").strip() or "(listo)", "tools": used}
        for c in calls:
            fn = c.get("function", {})
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            out = tools.call(fn.get("name", ""), args if isinstance(args, dict) else {})
            used.append(f"{fn.get('name')}({args}) -> {out.splitlines()[0][:120] if out else ''}")
            s.history.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": out})
    return {"reply": "Me quedé sin pasos; repite la orden más concreta.", "tools": used}
