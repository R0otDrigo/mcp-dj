"""The chat beside the decks: talk to the AI that mixes.

Providers:
  * anthropic - Claude through the official `anthropic` SDK (pip install "mcp-dj[claude]")
  * openai, gemini, openrouter, groq, deepseek, mistral, xai, ollama, lmstudio, custom
              - any AI with an OpenAI-compatible chat API, cloud or local; see chat_openai.py
  * none      - no AI: a small command parser in Spanish/English, always available
"""
from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass, field

from .tools import SPECS, DJTools

SYSTEM = """Eres el copiloto DJ de la persona: controlas su programa de DJ con herramientas.
- Responde en el idioma de la persona, corto y claro, como un DJ que habla en cabina.
- Antes de decidir, mira dj_status. Para elegir canciones usa dj_suggest o dj_library.
- Para mezclar: carga en el deck libre (dj_load) y usa dj_transition, o enciende dj_autopilot.
- Varía las transiciones (no siempre la misma) y explica en una línea por qué elegiste una canción
  (BPM, tonalidad Camelot, energía).
- Si te piden recomendaciones, da 3 opciones con su razón; no las cargues si no te lo piden.
- No inventes canciones: solo usa ids que vengan de las herramientas."""

MAX_TOOL_ROUNDS = 8


@dataclass
class ChatSettings:
    provider: str = "none"          # anthropic | openai | gemini | ollama | ... | none
    model: str = ""
    base_url: str = ""
    api_key: str = ""
    effort: str = "medium"


@dataclass
class Session:
    history: list = field(default_factory=list)
    family: str = ""                # "anthropic" or "openai": the two keep history in different shapes
    lock: threading.Lock = field(default_factory=threading.Lock)


class ChatAgent:
    def __init__(self, tools: DJTools):
        self.tools = tools
        self.sessions: dict[str, Session] = {}

    def session(self, sid: str) -> Session:
        return self.sessions.setdefault(sid, Session())

    def reset(self, sid: str) -> None:
        self.sessions.pop(sid, None)

    def ask(self, sid: str, text: str, settings: ChatSettings) -> dict:
        s = self.session(sid)
        from .chat_openai import resolve
        with s.lock:
            if settings.provider == "anthropic":
                self._switch(s, "anthropic")
                return self._claude(s, text, settings)
            if resolve(settings.provider) or settings.base_url and settings.provider not in ("", "none"):
                from .chat_openai import ask_openai
                self._switch(s, "openai")
                return ask_openai(self.tools, s, text, settings, SYSTEM)
            return {"reply": rule_based(self.tools, text), "tools": []}

    @staticmethod
    def _switch(s: Session, family: str) -> None:
        if s.family != family:
            s.history.clear()
            s.family = family

    # ---------------------------------------------------------------- Claude
    def _claude(self, s: Session, text: str, st: ChatSettings) -> dict:
        try:
            import anthropic
        except ImportError:
            return {"reply": 'Falta el paquete de Claude: pip install "mcp-dj[claude]"', "tools": []}
        client = anthropic.Anthropic(api_key=st.api_key) if st.api_key else anthropic.Anthropic()
        tools = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
                 for t in SPECS]
        s.history.append({"role": "user", "content": text})
        used: list[str] = []
        for _ in range(MAX_TOOL_ROUNDS):
            try:
                resp = client.beta.messages.create(
                    model=st.model or "claude-opus-5-6",
                    max_tokens=16000,
                    system=SYSTEM,
                    tools=tools,
                    messages=s.history,
                    output_config={"effort": st.effort or "medium"},
                    betas=["server-side-fallback-2026-07-01"],
                    fallbacks="default",
                )
            except anthropic.AuthenticationError:
                s.history.pop()
                return {"reply": "Claude no aceptó la clave. Revisa la API key o ejecuta `ant auth login`.", "tools": used}
            except anthropic.RateLimitError:
                s.history.pop()
                return {"reply": "Claude está limitando las peticiones; prueba en un momento.", "tools": used}
            except anthropic.APIStatusError as e:
                s.history.pop()
                return {"reply": f"Error de la API de Claude ({e.status_code}): {e.message}", "tools": used}
            except anthropic.APIConnectionError:
                s.history.pop()
                return {"reply": "No hay conexión con la API de Claude.", "tools": used}
            if resp.stop_reason == "schema_enforcement_failed":
                continue  # discard and ask again
            # keep the full content (thinking + tool_use blocks) in the history
            s.history.append({"role": "assistant", "content": resp.content})
            if resp.stop_reason == "refusal":
                return {"reply": "Claude no quiso responder a eso.", "tools": used}
            if resp.stop_reason != "tool_use":
                reply = "".join(b.text for b in resp.content if b.type == "text").strip()
                return {"reply": reply or "(listo)", "tools": used}
            results = []
            for b in resp.content:
                if b.type != "tool_use":
                    continue
                args = b.input if isinstance(b.input, dict) else {}
                out = self.tools.call(b.name, args)
                used.append(f"{b.name}({_short(args)}) -> {out.splitlines()[0][:120] if out else ''}")
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": out,
                                "is_error": out.startswith("error")})
            s.history.append({"role": "user", "content": results})
        return {"reply": "Me quedé sin pasos para esta orden; pídemelo de nuevo más concreto.", "tools": used}


def _short(args: dict) -> str:
    return ", ".join(f"{k}={v}" for k, v in args.items() if v not in (None, ""))[:80]


# -------------------------------------------------------------------- no-AI mode

HELP = ("Sin IA conectada entiendo órdenes cortas: estado · sugiere · busca <texto> · pon <texto> en A/B · "
        "mezcla [estilo] · automix on/off · flujo warmup|peak|cooldown|wave|steady · solo <género> · "
        "momento recepcion|cena|vals|fiesta|hora_loca|cierre · buena · mala · no van juntas · gustos · "
        "cola <texto> · analiza. Para hablar libre, elige una IA en Ajustes (Claude, OpenAI, Gemini, "
        "OpenRouter, Ollama u otra).")


def rule_based(tools: DJTools, text: str) -> str:
    t = text.strip().lower()
    deck_m = re.search(r"\b(?:en|deck|al?)\s*([ab12])\b", t)
    deck = {"a": 1, "b": 2, "1": 1, "2": 2}.get(deck_m.group(1)) if deck_m else None
    if t in ("", "ayuda", "help", "?"):
        return HELP
    if t.startswith(("estado", "status", "como va", "cómo va")):
        return tools.dj_status()
    if t.startswith(("sugi", "recomi", "suggest", "que sigue", "qué sigue")):
        return tools.dj_suggest(n=5)
    m = re.match(r"(?:busca|buscar|search)\s+(.+)", t)
    if m:
        return tools.dj_library(m.group(1))
    m = re.match(r"(?:pon|carga|load)\s+(.+?)(?:\s+(?:en|deck)\s*[ab12])?$", t)
    if m:
        q = m.group(1)
        if deck is None:
            st = tools.be.status()
            free = [d.deck for d in st.decks if not d.playing]
            deck = free[0] if free else 2
        return tools.dj_load(deck, q)
    m = re.match(r"(?:mezcla|mix|transici[oó]n)\s*(\w+)?", t)
    if m:
        style = m.group(1) or "auto"
        alias = {"eco": "echo_out", "echo": "echo_out", "filtro": "filter", "corte": "cut", "freno": "brake",
                 "bajos": "bass_swap", "largo": "blend", "loop": "loop_roll", "rebobina": "spinback"}
        style = alias.get(style, style)
        if tools.ap.running:
            return tools.dj_autopilot("next", style=None if style == "auto" else style)
        return tools.dj_transition(style=style)
    m = re.match(r"(?:automix|autopilot|piloto)\s*(on|off|si|sí|no)?", t)
    if m:
        on = (m.group(1) or "on") in ("on", "si", "sí")
        return tools.dj_autopilot("on" if on else "off")
    m = re.match(r"momento\s+(.+)", t)
    if m:
        return tools.dj_autopilot("set", moment=re.sub(r"\s+", "_", m.group(1).strip()))
    votes = {"buena": "good", "mala": "bad", "no van juntas": "bad_pair", "gustos": "status"}
    if t.strip() in votes:
        return tools.dj_vote(votes[t.strip()])
    m = re.match(r"(?:flujo|flow)\s+(\w+)", t)
    if m:
        return tools.dj_autopilot("set", flow=m.group(1))
    m = re.match(r"(?:solo|only)\s+(.+)", t)
    if m:
        return tools.dj_autopilot("set", genres=m.group(1))
    m = re.match(r"(?:cola|queue)\s+(.+)", t)
    if m:
        return tools.dj_autopilot("queue", ref=m.group(1))
    if t.startswith(("analiza", "analyze")):
        return tools.dj_analyze("missing")
    if t.startswith(("para", "stop", "pausa")):
        tools.ap.stop()
        return "automix apagado"
    return HELP


def history_to_json(s: Session) -> str:  # debugging helper
    def enc(o):
        return getattr(o, "model_dump", lambda: str(o))()
    return json.dumps(s.history, default=enc)[:5000]
