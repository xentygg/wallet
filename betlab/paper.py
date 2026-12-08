"""Modo papel: picks de partidos próximos, registrados ANTES del partido.

  picks   -> los modelos proponen candidatos; opcionalmente los agentes de Claude
             los revisan y el juez aprueba o descarta. Todo se guarda en el registro.
  settle  -> cuando los partidos terminan, se completan resultado, cuota de cierre y CLV.
  report  -> compara: todos los candidatos de los modelos vs. los aprobados y los
             descartados por los agentes. Así se mide si los agentes aportan valor.

Las apuestas son siempre de 1 unidad ficticia. Los candidatos descartados también
se liquidan (de forma hipotética) para comparar.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from . import data
from .backtest import SIDES, Config, choose_pick
from .market import devig
from .models import ANALYSTS

LEDGER_DIR = Path(__file__).resolve().parent.parent / "ledger"
LEDGER_COLUMNS = [
    "registrado", "date", "time", "league", "home", "away", "pick", "odds", "price_source",
    "p_market", "p_quant", "edge_quant", "modo", "estado", "p_final", "edge_final",
    "informe", "result", "score", "close_odds", "fair_close_p", "clv", "won", "profit",
]


# ---------------------------------------------------------------- picks
def find_candidates(leagues, price: str, cfg: Config, today: pd.Timestamp, days: int) -> list[dict]:
    cur = data.current_season_start(today)
    for league in leagues:  # la temporada en curso siempre se descarga de nuevo
        try:
            data.download_season(league, data.season_codes(cur, cur)[0], refresh=True)
        except Exception as exc:
            print(f"[aviso] {league}: no se pudo actualizar la temporada en curso: {exc}")
    history = data.load(leagues, data.season_codes(cur - 3, cur))
    fixtures = data.load_fixtures(leagues, price)
    fixtures = fixtures[(fixtures["date"] >= today) & (fixtures["date"] <= today + pd.Timedelta(days=days))]
    out = []
    for league, fx in fixtures.groupby("league"):
        hist = history[history["league"] == league].reset_index(drop=True)
        analysts = [ANALYSTS[name]() for name in cfg.analysts]
        for a in analysts:
            a.fit(hist, today)
        for r in fx.itertuples(index=False):
            preds = [a.predict_one(r.home, r.away) for a in analysts]
            if any(p is None for p in preds):
                continue
            arr = np.array(preds)
            odds3 = (r.odds_H, r.odds_D, r.odds_A)
            best = choose_pick(arr, odds3, cfg)
            if best is None:
                continue
            i, side, odds, edge, p, _ = best
            out.append({
                "date": r.date.date().isoformat(), "time": str(r.time), "league": league,
                "league_name": data.LEAGUES.get(league, league), "home": r.home, "away": r.away,
                "pick": side, "odds": float(odds), "price_source": price,
                "p_market": float(devig(*odds3)[i]), "p_quant": p, "edge": edge,
                "p_by_model": {a.name: float(arr[k, i]) for k, a in enumerate(analysts)},
            })
    return sorted(out, key=lambda c: -c["edge"])


def make_picks(leagues, price: str, cfg: Config, today: pd.Timestamp, days: int = 7,
               use_agents: bool = False, personas=None, max_reviews: int = 5,
               dry_run: bool = False, ledger_dir: Path = LEDGER_DIR) -> pd.DataFrame:
    candidates = find_candidates(leagues, price, cfg, today, days)
    ledger = load_ledger(ledger_dir)
    print(f"Candidatos de los modelos: {len(candidates)}")
    committee = None
    if use_agents and not dry_run:
        from .agents import Committee
        committee = Committee(personas=personas or ("noticias", "contexto", "abogado"),
                              today=today.date().isoformat())
    rows, reviewed = [], 0
    for c in candidates:
        if _already_logged(ledger, c, "agentes" if use_agents else "modelos"):
            print(f"  ya registrado: {c['home']} vs {c['away']} ({c['pick']})")
            continue
        row = {
            "registrado": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "date": c["date"], "time": c["time"], "league": c["league"], "home": c["home"],
            "away": c["away"], "pick": c["pick"], "odds": round(c["odds"], 3),
            "price_source": price, "p_market": round(c["p_market"], 4),
            "p_quant": round(c["p_quant"], 4), "edge_quant": round(c["edge"], 4),
            "modo": "modelos", "estado": "apuesta", "p_final": round(c["p_quant"], 4),
            "edge_final": round(c["edge"], 4), "informe": "",
        }
        if use_agents:
            if reviewed >= max_reviews:
                continue  # sin revisión no se registra: así el registro con agentes es comparable
            reviewed += 1
            if dry_run:
                from .agents import match_brief
                print("\n--- (simulación) se enviaría a los agentes ---\n" + match_brief(c))
                continue
            print(f"  revisando con agentes: {c['home']} vs {c['away']} ({c['pick']} @ {c['odds']:.2f})...")
            try:
                review = committee.review(c)
            except Exception as exc:  # AgentError u otro: se informa y se sigue
                print(f"    [error] {exc}")
                continue
            judge = review["juez"]
            p_final = judge["probabilidad_final"]
            edge_final = p_final * c["odds"] - 1
            approved = judge["decision"] == "apostar" and edge_final >= cfg.min_edge
            row.update({
                "modo": "agentes", "estado": "apuesta" if approved else "descartada",
                "p_final": round(p_final, 4), "edge_final": round(edge_final, 4),
                "informe": _save_report(ledger_dir, c, review),
            })
            print(f"    juez: {judge['decision']} | p={100 * p_final:.1f}% | valor={100 * edge_final:+.1f}%")
        rows.append(row)
    new = pd.DataFrame(rows, columns=LEDGER_COLUMNS)
    if not new.empty:
        save_ledger(pd.concat([ledger, new], ignore_index=True), ledger_dir)
    return new


def _already_logged(ledger: pd.DataFrame, c: dict, modo: str) -> bool:
    if ledger.empty:
        return False
    m = (ledger["date"] == c["date"]) & (ledger["home"] == c["home"]) & (ledger["away"] == c["away"])
    m &= ledger["modo"] == modo
    return bool(m.any())


def _save_report(ledger_dir: Path, c: dict, review: dict) -> str:
    folder = ledger_dir / "informes"
    folder.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9]+", "-", f"{c['date']}_{c['home']}_{c['away']}").strip("-")
    path = folder / f"{slug}.json"
    path.write_text(json.dumps({"candidato": c, **review}, ensure_ascii=False, indent=2))
    return str(path.relative_to(ledger_dir))


# ---------------------------------------------------------------- registro
def load_ledger(ledger_dir: Path = LEDGER_DIR) -> pd.DataFrame:
    path = ledger_dir / "picks.csv"
    if not path.exists():
        return pd.DataFrame(columns=LEDGER_COLUMNS)
    return pd.read_csv(path, dtype={"date": str, "time": str, "result": str, "score": str,
                                    "informe": str}, keep_default_na=False, na_values=[""])


def save_ledger(df: pd.DataFrame, ledger_dir: Path = LEDGER_DIR) -> None:
    ledger_dir.mkdir(parents=True, exist_ok=True)
    df[LEDGER_COLUMNS].to_csv(ledger_dir / "picks.csv", index=False)


# ---------------------------------------------------------------- settle
def settle(today: pd.Timestamp, ledger_dir: Path = LEDGER_DIR) -> int:
    ledger = load_ledger(ledger_dir)
    if ledger.empty:
        return 0
    settle_cols = ["result", "score", "close_odds", "fair_close_p", "clv", "won", "profit"]
    ledger[settle_cols] = ledger[settle_cols].astype(object)
    pending = ledger["result"].isna() & (pd.to_datetime(ledger["date"]) < today)
    n = 0
    cache: dict = {}
    for idx in ledger.index[pending]:
        row = ledger.loc[idx]
        date = pd.Timestamp(row["date"])
        start = data.current_season_start(date)
        key = (row["league"], start, row["price_source"])
        if key not in cache:
            season = data.season_codes(start, start)[0]
            path = data.download_season(row["league"], season, refresh=True)
            cache[key] = data.tidy(data._read_csv(path), row["league"], season, row["price_source"])
        res = cache[key]
        m = res[(res["date"] == date) & (res["home"] == row["home"]) & (res["away"] == row["away"])]
        if m.empty:
            continue  # aún sin resultado publicado (o partido aplazado)
        r = m.iloc[0]
        i = SIDES.index(row["pick"])
        ref = (r["ref_close_H"], r["ref_close_D"], r["ref_close_A"])
        fair = float(devig(*ref)[i]) if np.all(np.isfinite(ref)) else np.nan
        won = r["result"] == row["pick"]
        ledger.loc[idx, settle_cols] = [
            r["result"], f"{r['hg']}-{r['ag']}", r[f"close_{row['pick']}"], round(fair, 4),
            round(row["odds"] * fair - 1, 4) if np.isfinite(fair) else np.nan,
            bool(won), round(row["odds"] - 1 if won else -1.0, 3),
        ]
        n += 1
    save_ledger(ledger, ledger_dir)
    return n


# ---------------------------------------------------------------- report
def report(ledger_dir: Path = LEDGER_DIR) -> pd.DataFrame:
    ledger = load_ledger(ledger_dir)
    done = ledger[ledger["result"].notna()].copy()
    groups = {
        "Todos los candidatos de los modelos": done,
        "Solo modelos (sin agentes)": done[done["modo"] == "modelos"],
        "Aprobados por los agentes": done[(done["modo"] == "agentes") & (done["estado"] == "apuesta")],
        "Descartados por los agentes (hipotético)": done[(done["modo"] == "agentes") & (done["estado"] == "descartada")],
    }
    rows = []
    for name, g in groups.items():
        if g.empty:
            rows.append({"grupo": name, "picks": 0})
            continue
        won = g["won"].astype(str).str.lower() == "true"
        profit = g["profit"].astype(float)
        rows.append({
            "grupo": name, "picks": len(g), "aciertos_%": round(100 * won.mean(), 1),
            "cuota_media": round(g["odds"].astype(float).mean(), 2),
            "ganancia_u": round(profit.sum(), 2), "ROI_%": round(100 * profit.mean(), 1),
            "CLV_medio_%": round(100 * g["clv"].astype(float).mean(), 2),
        })
    pending = int(ledger["result"].isna().sum())
    print(f"Picks registrados: {len(ledger)} | liquidados: {len(done)} | pendientes: {pending}")
    return pd.DataFrame(rows).set_index("grupo")
