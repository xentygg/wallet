"""Backtest walk-forward: los analistas solo ven el pasado, apuestan y se mide.

Flujo por cada bloque de días (por defecto, una semana):
  1. Cada analista se re-entrena con los partidos anteriores al bloque.
  2. Cada analista da probabilidades 1X2 para los partidos del bloque.
  3. El "comité" decide: solo se apuesta si hay valor (p * cuota - 1 >= umbral)
     según la regla de consenso elegida.
  4. Se registra la apuesta con la cuota tomada y la de cierre (para CLV).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy import stats

from .market import devig, kelly_fraction, log_loss
from .models import ANALYSTS

SIDES = ["H", "D", "A"]


@dataclass
class Config:
    analysts: list[str] = field(default_factory=lambda: ["dixon_coles", "elo"])
    consensus: str = "all"  # all = todos ven valor | avg = promedio con valor | any
    min_edge: float = 0.05  # valor esperado mínimo (5%)
    min_odds: float = 1.5
    max_odds: float = 6.0
    sides: tuple = ("H", "D", "A")
    staking: str = "flat"  # flat = 1 unidad | kelly = Kelly fraccional
    kelly_frac: float = 0.25
    kelly_cap: float = 0.03  # máx 3% del bankroll por apuesta
    bankroll: float = 100.0
    block_days: int = 7


@dataclass
class Result:
    bets: pd.DataFrame
    predictions: pd.DataFrame
    config: Config


def run(df: pd.DataFrame, test_from: pd.Timestamp, cfg: Config, verbose: bool = True) -> Result:
    bets, preds = [], []
    bankroll = cfg.bankroll
    for league, ldf in df.groupby("league", sort=False):
        ldf = ldf.reset_index(drop=True)
        analysts = [ANALYSTS[name]() for name in cfg.analysts]
        test = ldf[ldf["date"] >= test_from]
        if test.empty:
            continue
        start = test["date"].min().normalize()
        end = test["date"].max()
        n_blocks = 0
        while start <= end:
            stop = start + pd.Timedelta(days=cfg.block_days)
            block = ldf[(ldf["date"] >= start) & (ldf["date"] < stop)]
            if not block.empty:
                for a in analysts:
                    a.fit(ldf, start)  # solo usa partidos con fecha < start
                probs = {a.name: a.predict(block) for a in analysts}
                pb = _predictions_frame(block, probs)
                preds.append(pb)
                new_bets = _decide(pb, cfg, bankroll)
                if not new_bets.empty:
                    bankroll += new_bets["profit"].sum() if cfg.staking == "kelly" else 0.0
                    bets.append(new_bets)
                n_blocks += 1
            start = stop
        if verbose:
            nb = sum(len(b) for b in bets if not b.empty and b["league"].iat[0] == league)
            print(f"[{league}] {n_blocks} bloques evaluados, {nb} apuestas")
    bets_df = pd.concat(bets, ignore_index=True) if bets else pd.DataFrame()
    preds_df = pd.concat(preds, ignore_index=True) if preds else pd.DataFrame()
    if not bets_df.empty:
        bets_df = bets_df.sort_values("date").reset_index(drop=True)
    return Result(bets_df, preds_df, cfg)


def _predictions_frame(block: pd.DataFrame, probs: dict) -> pd.DataFrame:
    out = block.copy()
    stack = []
    for name, p in probs.items():
        for s in SIDES:
            out[f"{name}_p{s}"] = p[f"p{s}"].values
        stack.append(p[["pH", "pD", "pA"]].to_numpy())
    arr = np.stack(stack)  # (analistas, partidos, 3)
    mean = arr.mean(axis=0)  # NaN si algún analista no opina
    for i, s in enumerate(SIDES):
        out[f"cons_p{s}"] = mean[:, i]
    out["probs_arr"] = list(np.transpose(arr, (1, 0, 2)))
    return out


def choose_pick(arr: np.ndarray, odds3, cfg: Config):
    """Regla del comité cuantitativo para un partido.

    arr: probabilidades (analistas, 3) en orden H, D, A; odds3: cuotas (H, D, A).
    Devuelve (índice, lado, cuota, valor_consenso, p_consenso, valores_por_analista) o None.
    """
    if np.isnan(arr).any():
        return None
    best = None
    for i, s in enumerate(SIDES):
        if s not in cfg.sides:
            continue
        odds = odds3[i]
        if not np.isfinite(odds) or odds < cfg.min_odds or odds > cfg.max_odds:
            continue
        edges = arr[:, i] * odds - 1
        cons_p = float(arr[:, i].mean())
        cons_edge = cons_p * odds - 1
        if cfg.consensus == "all":
            ok = bool((edges >= cfg.min_edge).all())
        elif cfg.consensus == "any":
            ok = bool((edges >= cfg.min_edge).any())
        else:
            ok = cons_edge >= cfg.min_edge
        if ok and (best is None or cons_edge > best[3]):
            best = (i, s, odds, cons_edge, cons_p, edges)
    return best


def _decide(pb: pd.DataFrame, cfg: Config, bankroll: float) -> pd.DataFrame:
    rows = []
    for r in pb.itertuples(index=False):
        best = choose_pick(r.probs_arr, (r.odds_H, r.odds_D, r.odds_A), cfg)
        if best is None:
            continue
        i, s, odds, edge, p, edges = best
        if cfg.staking == "kelly":
            stake = bankroll * min(cfg.kelly_cap, cfg.kelly_frac * kelly_fraction(p, odds))
        else:
            stake = 1.0
        won = r.result == s
        ref = (r.ref_close_H, r.ref_close_D, r.ref_close_A)
        fair_close = devig(*ref)[i] if np.all(np.isfinite(ref)) else np.nan
        close_odds = getattr(r, f"close_{s}")
        rows.append(
            {
                "date": r.date, "league": r.league, "season": r.season,
                "home": r.home, "away": r.away, "pick": s, "result": r.result,
                "score": f"{r.hg}-{r.ag}", "odds": odds, "close_odds": close_odds,
                "p_model": p, "edge": edge,
                "agree": int((edges >= cfg.min_edge).sum()), "n_analysts": len(edges),
                "fair_close_p": fair_close,
                # CLV: cuánto valía tu cuota frente a la probabilidad justa al cierre
                "clv": odds * fair_close - 1 if np.isfinite(fair_close) else np.nan,
                "stake": stake, "won": won,
                "profit": stake * (odds - 1) if won else -stake,
            }
        )
    return pd.DataFrame(rows)


def summarize(res: Result) -> dict:
    b = res.bets
    out: dict = {}
    if not res.predictions.empty:
        p = res.predictions
        cols = ["cons_pH", "cons_pD", "cons_pA"]
        ok = p[cols].notna().all(axis=1) & p[["ref_close_H", "ref_close_D", "ref_close_A"]].notna().all(axis=1)
        ok &= p[["odds_H", "odds_D", "odds_A"]].notna().all(axis=1)
        q = p[ok]
        y = q["result"].map({"H": 0, "D": 1, "A": 2}).to_numpy()
        out["partidos_evaluados"] = int(len(q))
        out["logloss_modelo"] = log_loss(q[cols].to_numpy(), y)
        out["logloss_mercado_apertura"] = log_loss(devig(q["odds_H"], q["odds_D"], q["odds_A"]), y)
        out["logloss_mercado_cierre"] = log_loss(
            devig(q["ref_close_H"], q["ref_close_D"], q["ref_close_A"]), y)
    if b.empty:
        out["apuestas"] = 0
        return out
    ret = b["profit"] / b["stake"]
    equity = b["profit"].cumsum()
    t, pval = stats.ttest_1samp(ret, 0.0, alternative="greater") if len(b) > 2 else (np.nan, np.nan)
    out.update(
        {
            "apuestas": int(len(b)),
            "aciertos_%": 100 * b["won"].mean(),
            "cuota_media": b["odds"].mean(),
            "apostado": b["stake"].sum(),
            "ganancia": b["profit"].sum(),
            "ROI_%": 100 * b["profit"].sum() / b["stake"].sum(),
            "CLV_medio_%": 100 * b["clv"].mean(),
            "CLV_positivo_%": 100 * (b["clv"] > 0).mean(),
            "max_drawdown": float((equity.cummax() - equity).max()),
            "p_valor_ROI>0": float(pval),
        }
    )
    return out


def by_group(res: Result, col: str) -> pd.DataFrame:
    b = res.bets
    if b.empty:
        return pd.DataFrame()
    g = b.groupby(col)
    return pd.DataFrame(
        {
            "apuestas": g.size(),
            "aciertos_%": 100 * g["won"].mean(),
            "ganancia": g["profit"].sum(),
            "ROI_%": 100 * g["profit"].sum() / g["stake"].sum(),
            "CLV_medio_%": 100 * g["clv"].mean(),
        }
    ).round(2)
