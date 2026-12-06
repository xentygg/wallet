import numpy as np
import pandas as pd
import pytest

from betlab import backtest
from betlab.market import devig, kelly_fraction
from betlab.models import DixonColes, Elo


def synthetic_league(n_seasons=3, seed=0):
    """Liga sintética: 10 equipos con fuerza conocida, ida y vuelta por temporada."""
    rng = np.random.default_rng(seed)
    teams = [f"T{i}" for i in range(10)]
    strength = dict(zip(teams, np.linspace(-0.5, 0.5, 10)))
    rows = []
    date = pd.Timestamp("2018-08-01")
    for s in range(n_seasons):
        for h in teams:
            for a in teams:
                if h == a:
                    continue
                lam = np.exp(0.2 + strength[h] - strength[a] + 0.1)
                mu = np.exp(0.1 + strength[a] - strength[h])
                rows.append({"league": "X", "season": str(s), "date": date, "home": h, "away": a,
                             "hg": rng.poisson(lam), "ag": rng.poisson(mu)})
                date += pd.Timedelta(days=1)
        date += pd.Timedelta(days=90)
    df = pd.DataFrame(rows)
    df["result"] = np.select([df.hg > df.ag, df.hg == df.ag], ["H", "D"], "A")
    for p in ("odds", "close", "ref_close"):
        df[f"{p}_H"], df[f"{p}_D"], df[f"{p}_A"] = 2.6, 3.4, 2.9
    return df


def test_devig_sums_to_one():
    p = devig(1.9, 3.5, 4.2)
    assert p.sum() == pytest.approx(1.0)
    assert p[0] > p[2] > 0


def test_kelly():
    assert kelly_fraction(0.5, 2.0) == 0
    assert kelly_fraction(0.6, 2.0) == pytest.approx(0.2)
    assert kelly_fraction(0.3, 2.0) == 0


@pytest.mark.parametrize("cls", [DixonColes, Elo])
def test_analyst_probabilities_and_ordering(cls):
    df = synthetic_league()
    a = cls()
    a.fit(df, df["date"].max() + pd.Timedelta(days=1))
    p = a.predict_one("T9", "T0")
    assert sum(p) == pytest.approx(1.0, abs=1e-6)
    assert p[0] > p[2]  # el fuerte de local es favorito
    assert a.predict_one("T9", "Desconocido") is None


@pytest.mark.parametrize("cls", [DixonColes, Elo])
def test_no_lookahead(cls):
    """Cambiar resultados futuros no debe cambiar la predicción de hoy."""
    df = synthetic_league()
    as_of = df["date"].iloc[len(df) // 2]
    tampered = df.copy()
    future = tampered["date"] >= as_of
    tampered.loc[future, ["hg", "ag"]] = (9, 0)
    a, b = cls(), cls()
    a.fit(df, as_of)
    b.fit(tampered, as_of)
    assert a.predict_one("T3", "T6") == pytest.approx(b.predict_one("T3", "T6"))


def test_backtest_runs_and_summarizes():
    df = synthetic_league()
    cfg = backtest.Config(min_edge=0.02)
    test_from = df["date"].iloc[2 * len(df) // 3]
    res = backtest.run(df, test_from, cfg, verbose=False)
    s = backtest.summarize(res)
    assert s["partidos_evaluados"] > 0
    assert s["apuestas"] > 0
    assert (res.bets["date"] >= test_from).all()
    assert set(res.bets["agree"]) == {2}  # consenso "all": todos coinciden
