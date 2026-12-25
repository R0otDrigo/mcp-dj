"""Any AI that speaks the OpenAI chat-completions format, with tool calling.

That covers most providers today: OpenAI, Google Gemini, OpenRouter (hundreds of models), Groq,
DeepSeek, Mistral, xAI, and local servers such as Ollama, LM Studio, llama.cpp or vLLM.
Use provider "custom" with a base_url for anything not listed in PROVIDERS.

Pick a model that supports tool calling (function calling).
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass

from .tools import SPECS


@dataclass(frozen=True)
class Provider:
    label: str
    base_url: str
    key_env: str = ""          # environment variable read when no key is given
    default_model: str = ""    # only for local servers; cloud models change too often to hardcode
    needs_key: bool = True


PROVIDERS: dict[str, Provider] = {
    "openai": Provider("OpenAI", "https://api.openai.com/v1", "OPENAI_API_KEY"),
    "gemini": Provider("Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
    "openrouter": Provider("OpenRouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "groq": Provider("Groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "deepseek": Provider("DeepSeek", "https://api.deepseek.com/v1", "DEEPSEEK_API_KEY"),
    "mistral": Provider("Mistral", "https://api.mistral.ai/v1", "MISTRAL_API_KEY"),
    "xai": Provider("xAI (Grok)", "https://api.x.ai/v1", "XAI_API_KEY"),
    "ollama": Provider("Ollama", "http://127.0.0.1:11434/v1", default_model="qwen2.5:7b", needs_key=False),
    "lmstudio": Provider("LM Studio", "http://127.0.0.1:1234/v1", needs_key=False),
    "custom": Provider("Otro (compatible con OpenAI)", "", needs_key=False),  # never send a known key to an unknown URL
}
ALIASES = {"local": "ollama"}  # old name kept for existing configs and browsers


def resolve(name: str) -> tuple[str, Provider] | None:
    name = ALIASES.get(name, name)
    p = PROVIDERS.get(name)
    return (name, p) if p else None


def _post(url: str, body: dict, key: str = "", timeout: float = 120) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": f"Bearer {key}"} if key else {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _http_error(e: urllib.error.HTTPError, label: str) -> str:
    try:
        detail = json.loads(e.read().decode() or "{}")
        if isinstance(detail, list):
            detail = detail[0] if detail else {}
        msg = (detail.get("error") or {}).get("message") if isinstance(detail.get("error"), dict) else detail.get("error")
    except Exception:  # noqa: BLE001
        msg = None
    if e.code in (401, 403):
        return f"{label} no aceptó la API key ({e.code}). Revísala en Ajustes o en la variable de entorno."
    if e.code == 429:
        return f"{label} está limitando las peticiones; prueba en un momento."
    return f"Error de {label} ({e.code}): {msg or e.reason}"


def ask_openai(tools, s, text: str, st, system: str) -> dict:
    found = resolve(st.provider) or ("custom", PROVIDERS["custom"])
    name, prov = found
    label = prov.label
    base = (st.base_url or prov.base_url).rstrip("/")
    if not base:
        return {"reply": "Falta la URL del servidor (base_url) para este proveedor.", "tools": []}
    model = st.model or prov.default_model
    if not model:
        return {"reply": f"Escribe en Ajustes qué modelo de {label} quieres usar (uno que soporte herramientas).",
                "tools": []}
    key = st.api_key or (os.environ.get(prov.key_env, "") if prov.key_env else "")
    if prov.needs_key and not key:
        return {"reply": f"Falta la API key de {label}: pégala en Ajustes o define {prov.key_env}.", "tools": []}

    fns = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                             "parameters": t["parameters"]}} for t in SPECS]
    if not s.history or s.history[0].get("role") != "system":
        s.history.insert(0, {"role": "system", "content": system})
    start = len(s.history)
    s.history.append({"role": "user", "content": text})
    used: list[str] = []
    for _ in range(8):
        try:
            data = _post(f"{base}/chat/completions", {"model": model, "messages": s.history, "tools": fns,
                                                      "temperature": 0.4}, key)
        except urllib.error.HTTPError as e:
            del s.history[start:]
            return {"reply": _http_error(e, label), "tools": used}
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            del s.history[start:]
            return {"reply": f"No pude conectar con {label} en {base}: {e}", "tools": used}
        try:
            msg = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            del s.history[start:]
            return {"reply": f"{label} devolvió una respuesta que no entiendo: {str(data)[:200]}", "tools": used}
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
