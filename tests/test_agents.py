"""Tests del comité de agentes con un cliente falso (sin llamadas reales a la API)."""
import json
from types import SimpleNamespace

import pandas as pd

from betlab import agents, paper
from betlab.backtest import Config

CANDIDATE = {
    "date": "2026-12-12", "time": "15:00", "league": "E0", "league_name": "Premier",
    "home": "Leeds", "away": "Ipswich", "pick": "A", "odds": 7.0, "price_source": "avg",
    "p_market": 0.14, "p_quant": 0.17, "edge": 0.19, "p_by_model": {"dixon_coles": 0.18, "elo": 0.16},
}


def _msg(text, stop="end_turn"):
    return SimpleNamespace(stop_reason=stop, container=None,
                           content=[SimpleNamespace(type="text", text=text)])


class FakeClient:
    def __init__(self, judge_decision="apostar", judge_p=0.2):
        self.calls = []
        self.judge = {"decision": judge_decision, "probabilidad_final": judge_p, "razonamiento": "ok"}
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        assert kw["model"] == agents.MODEL and kw["fallbacks"] == "default"
        fmt = kw.get("output_config", {}).get("format")
        if fmt is None:  # investigación: la primera llamada se pausa
            paused = len(kw["messages"]) == 1
            return _msg("notas parciales" if paused else "notas finales", "pause_turn" if paused else "end_turn")
        if "decision" in fmt["schema"]["properties"]:
            return _msg(json.dumps(self.judge))
        return _msg(json.dumps({"postura": "a_favor", "ajuste_probabilidad": 25, "confianza": "media",
                                "hechos_clave": ["dato"], "resumen": "resumen"}))


def test_committee_review_flow():
    fake = FakeClient()
    c = agents.Committee(personas=("noticias", "abogado"), client=fake, today="2026-12-08")
    out = c.review(CANDIDATE)
    assert [v["analista"] for v in out["analistas"]] == ["noticias", "abogado"]
    assert out["analistas"][0]["ajuste_probabilidad"] == 10.0  # recortado a ±10
    assert "notas parciales" in out["analistas"][0]["notas"] and "notas finales" in out["analistas"][0]["notas"]
    research = [k for k in fake.calls if "tools" in k]
    assert len(research) == 4  # 2 analistas x (pausa + reanudación)
    assert research[1]["messages"][-1]["role"] == "assistant"  # se reanuda sin mensaje extra
    assert out["juez"]["decision"] == "apostar"


def test_make_picks_with_agents_logs_decision(tmp_path, monkeypatch):
    monkeypatch.setattr(paper, "find_candidates", lambda *a, **k: [dict(CANDIDATE)])
    real = agents.Committee
    for decision, p, estado in [("apostar", 0.2, "apuesta"), ("pasar", 0.2, "descartada"),
                                ("apostar", 0.14, "descartada")]:
        d = tmp_path / f"{decision}_{p}"
        monkeypatch.setattr(agents, "Committee",
                            lambda personas, today, _d=decision, _p=p: real(
                                personas=personas, today=today, client=FakeClient(_d, _p)))
        new = paper.make_picks(["E0"], "avg", Config(), pd.Timestamp("2026-12-08"),
                               use_agents=True, ledger_dir=d)
        assert new.iloc[0]["estado"] == estado
        assert (d / new.iloc[0]["informe"]).exists()
        # una segunda ejecución no duplica el pick
        again = paper.make_picks(["E0"], "avg", Config(), pd.Timestamp("2026-12-08"),
                                 use_agents=True, ledger_dir=d)
        assert again.empty and len(paper.load_ledger(d)) == 1
