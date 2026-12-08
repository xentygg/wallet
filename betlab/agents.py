"""Agentes de Claude como analistas cualitativos.

Los modelos cuantitativos proponen candidatos con valor. Cada agente revisa el
candidato desde su enfoque (investiga en la web y luego emite un veredicto
estructurado). Al final, un juez lee todo y decide si la apuesta pasa.

Importante: estos agentes NO se pueden validar con backtest histórico (Claude
podría conocer los resultados y la web los revelaría). Se validan solo en modo
papel: picks registrados antes del partido y liquidados después (CLV y ROI).
"""
from __future__ import annotations

import json
from dataclasses import dataclass

import anthropic

MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
WEB_SEARCH = {"type": "web_search_20260318", "name": "web_search", "max_uses": 6}
MAX_RESUMES = 4
SIDE_NAMES = {"H": "gana el local", "D": "empate", "A": "gana el visitante"}


@dataclass(frozen=True)
class Persona:
    key: str
    title: str
    focus: str


PERSONAS = {
    "noticias": Persona(
        "noticias", "Analista de noticias del equipo",
        "Lesiones, sanciones, dudas, alineaciones probables, rotaciones anunciadas y "
        "declaraciones de los entrenadores. Distingue lo confirmado de los rumores.",
    ),
    "contexto": Persona(
        "contexto", "Analista de contexto y motivación",
        "Calendario (partidos de copa o europeos antes/después, días de descanso), qué se "
        "juega cada equipo en la tabla, cambios de entrenador, derbis, viajes y clima.",
    ),
    "abogado": Persona(
        "abogado", "Abogado del diablo",
        "Tu trabajo es encontrar las mejores razones por las que esta apuesta es un error y "
        "el mercado tiene razón. Busca lo que los modelos estadísticos no ven y que el "
        "mercado sí podría estar descontando.",
    ),
}

VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "postura": {"type": "string", "enum": ["a_favor", "neutral", "en_contra"]},
        "ajuste_probabilidad": {
            "type": "number",
            "description": "Puntos porcentuales a sumar o restar a la probabilidad del modelo "
                           "para el resultado propuesto, entre -10 y 10.",
        },
        "confianza": {"type": "string", "enum": ["baja", "media", "alta"]},
        "hechos_clave": {"type": "array", "items": {"type": "string"}},
        "resumen": {"type": "string"},
    },
    "required": ["postura", "ajuste_probabilidad", "confianza", "hechos_clave", "resumen"],
    "additionalProperties": False,
}

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "enum": ["apostar", "pasar"]},
        "probabilidad_final": {
            "type": "number",
            "description": "Tu estimación final de probabilidad (0 a 1) del resultado propuesto.",
        },
        "razonamiento": {"type": "string"},
    },
    "required": ["decision", "probabilidad_final", "razonamiento"],
    "additionalProperties": False,
}


class AgentError(RuntimeError):
    pass


def match_brief(c: dict) -> str:
    """Descripción del candidato que reciben todos los agentes."""
    return (
        f"Partido: {c['home']} (local) vs {c['away']} (visitante)\n"
        f"Liga: {c['league_name']} | Fecha: {c['date']} {c.get('time', '')}\n"
        f"Apuesta propuesta: {c['pick']} ({SIDE_NAMES[c['pick']]}) a cuota {c['odds']:.2f}\n"
        f"Probabilidad implícita del mercado (sin margen): {100 * c['p_market']:.1f}%\n"
        f"Probabilidad de los modelos estadísticos: {100 * c['p_quant']:.1f}% "
        f"({', '.join(f'{k}: {100 * v:.1f}%' for k, v in c['p_by_model'].items())})\n"
        f"Valor esperado según los modelos: {100 * c['edge']:+.1f}%\n"
        "Los modelos solo usan resultados y goles históricos: no saben nada de lesiones, "
        "alineaciones, calendario ni noticias."
    )


class Committee:
    def __init__(self, personas=("noticias", "contexto", "abogado"), client=None,
                 model: str = MODEL, today: str = ""):
        self.personas = [PERSONAS[p] for p in personas]
        self.client = client or anthropic.Anthropic()
        self.model = model
        self.today = today

    # -- llamadas a la API -------------------------------------------------
    def _create(self, **kwargs):
        try:
            resp = self.client.beta.messages.create(
                model=self.model, betas=[FALLBACK_BETA], fallbacks="default", **kwargs
            )
        except anthropic.AuthenticationError as e:
            raise AgentError("API key de Anthropic inválida o ausente (ANTHROPIC_API_KEY).") from e
        except anthropic.RateLimitError as e:
            raise AgentError("Límite de uso de la API alcanzado; intenta más tarde.") from e
        except anthropic.APIStatusError as e:
            raise AgentError(f"Error de la API ({e.status_code}): {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise AgentError("No se pudo conectar con la API de Anthropic.") from e
        if resp.stop_reason == "refusal":
            raise AgentError("El modelo declinó la solicitud.")
        return resp

    def _research(self, persona: Persona, brief: str) -> str:
        system = (
            f"Eres el {persona.title.lower()} de un comité que evalúa apuestas deportivas. "
            f"Tu enfoque: {persona.focus}\n"
            f"Hoy es {self.today}. El partido aún no se ha jugado. Busca información reciente "
            "y fiable, y anota la fuente y la fecha de cada dato. Si no encuentras algo, dilo."
        )
        messages = [{"role": "user", "content": brief + "\n\nInvestiga y escribe tus notas."}]
        container = None
        for _ in range(MAX_RESUMES + 1):
            kwargs = {"container": container} if container else {}
            resp = self._create(
                max_tokens=16000, system=system, tools=[WEB_SEARCH],
                output_config={"effort": "medium"}, messages=messages, **kwargs,
            )
            if getattr(resp, "container", None):
                container = resp.container.id
            messages.append({"role": "assistant", "content": resp.content})
            if resp.stop_reason != "pause_turn":
                break
        notes = "\n".join(b.text for m in messages if m["role"] == "assistant"
                          for b in m["content"] if b.type == "text")
        if not notes.strip():
            raise AgentError(f"{persona.title}: sin notas de investigación.")
        return notes

    def _structured(self, system: str, content: str, schema: dict, effort: str) -> dict:
        resp = self._create(
            max_tokens=16000, system=system, output_config={
                "effort": effort, "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": content}],
        )
        text = next((b.text for b in resp.content if b.type == "text"), "")
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise AgentError("Respuesta estructurada inválida.") from e

    # -- flujo del comité --------------------------------------------------
    def analyst(self, persona: Persona, brief: str) -> dict:
        notes = self._research(persona, brief)
        verdict = self._structured(
            system=f"Eres el {persona.title.lower()} de un comité de apuestas. Sé concreto y honesto.",
            content=f"{brief}\n\nTus notas de investigación:\n{notes}\n\n"
                    "Emite tu veredicto sobre la apuesta propuesta desde tu enfoque.",
            schema=VERDICT_SCHEMA, effort="low",
        )
        verdict["ajuste_probabilidad"] = max(-10.0, min(10.0, float(verdict["ajuste_probabilidad"])))
        verdict["analista"] = persona.key
        verdict["notas"] = notes
        return verdict

    def judge(self, brief: str, verdicts: list[dict]) -> dict:
        reports = "\n\n".join(
            f"### {v['analista']} — postura: {v['postura']}, ajuste: {v['ajuste_probabilidad']:+.1f} pp, "
            f"confianza: {v['confianza']}\n{v['resumen']}\nHechos clave:\n"
            + "\n".join(f"- {h}" for h in v["hechos_clave"])
            for v in verdicts
        )
        out = self._structured(
            system=(
                "Eres el juez de un comité de apuestas. Solo apruebas una apuesta si, tras leer "
                "los informes, sigue habiendo valor real frente a la cuota. Ante la duda, pasa: "
                "el mercado suele tener razón y una apuesta no hecha no pierde dinero."
            ),
            content=f"{brief}\n\nInformes de los analistas:\n\n{reports}\n\nDecide.",
            schema=JUDGE_SCHEMA, effort="high",
        )
        out["probabilidad_final"] = max(0.0, min(1.0, float(out["probabilidad_final"])))
        return out

    def review(self, candidate: dict) -> dict:
        brief = match_brief(candidate)
        verdicts = [self.analyst(p, brief) for p in self.personas]
        decision = self.judge(brief, verdicts)
        return {"brief": brief, "analistas": verdicts, "juez": decision}
