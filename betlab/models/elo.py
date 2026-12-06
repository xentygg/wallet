"""Analista Elo: ratings por resultado + logit ordenado para obtener 1X2.

A diferencia de Dixon-Coles (que modela goles), este analista solo mira
resultados y margen de victoria. Que los analistas sean distintos es lo que
le da valor a que coincidan.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from .base import Analyst


class Elo(Analyst):
    name = "elo"

    def __init__(self, k: float = 20.0, home_adv: float = 60.0, new_team: float = 1400.0,
                 season_regress: float = 0.2, min_matches: int = 6, fit_window: int = 2000):
        self.k = k
        self.home_adv = home_adv
        self.new_team = new_team
        self.season_regress = season_regress
        self.min_matches = min_matches
        self.fit_window = fit_window
        self._reset()

    def _reset(self):
        self.ratings: dict[str, float] = {}
        self.last_seen: dict[str, pd.Timestamp] = {}
        self.n_matches: dict[str, int] = {}
        self._diffs: list[float] = []
        self._outcomes: list[int] = []  # 0 = A, 1 = D, 2 = H
        self._processed_until = None
        self._n_processed = 0

    def _rating(self, team: str, date: pd.Timestamp) -> float:
        r = self.ratings.get(team, self.new_team)
        last = self.last_seen.get(team)
        if last is not None and (date - last).days > 60:  # pretemporada: regresión a la media
            r = r + self.season_regress * (1500.0 - r)
            self.ratings[team] = r
        return r

    def fit(self, history: pd.DataFrame, as_of: pd.Timestamp) -> None:
        h = history[history["date"] < as_of]
        # Procesamiento incremental: solo partidos nuevos desde la última llamada.
        if self._processed_until is not None and len(h) < self._n_processed:
            self._reset()
        new = h.iloc[self._n_processed :]
        for row in new.itertuples(index=False):
            rh = self._rating(row.home, row.date)
            ra = self._rating(row.away, row.date)
            diff = rh + self.home_adv - ra
            self._diffs.append(diff / 100.0)
            outcome = 2 if row.hg > row.ag else (1 if row.hg == row.ag else 0)
            self._outcomes.append(outcome)
            expected = 1.0 / (1.0 + 10 ** (-diff / 400.0))
            score = outcome / 2.0
            gd = abs(row.hg - row.ag)
            mult = 1.0 if gd <= 1 else (1.5 if gd == 2 else (11 + gd) / 8.0)
            delta = self.k * mult * (score - expected)
            self.ratings[row.home] = rh + delta
            self.ratings[row.away] = ra - delta
            for t in (row.home, row.away):
                self.last_seen[t] = row.date
                self.n_matches[t] = self.n_matches.get(t, 0) + 1
        self._n_processed = len(h)
        self._processed_until = as_of
        self._as_of = as_of
        self._fit_link()

    def _fit_link(self):
        d = np.array(self._diffs[-self.fit_window :])
        o = np.array(self._outcomes[-self.fit_window :])
        if len(d) < 100:
            self.link = (1.0, -0.6, 0.6)
            return

        def nll(p):
            b, c1, gap = p
            c2 = c1 + math.exp(gap)
            pa = _sig(c1 - b * d)
            pad = _sig(c2 - b * d)
            probs = np.stack([pa, pad - pa, 1 - pad], axis=1)
            return -np.sum(np.log(np.clip(probs[np.arange(len(o)), o], 1e-12, None)))

        res = minimize(nll, x0=[0.5, -0.6, 0.2], method="Nelder-Mead")
        b, c1, gap = res.x
        self.link = (b, c1, c1 + math.exp(gap))

    def predict_one(self, home: str, away: str):
        if min(self.n_matches.get(home, 0), self.n_matches.get(away, 0)) < self.min_matches:
            return None
        date = self._as_of
        rh = self._peek(home, date)
        ra = self._peek(away, date)
        d = (rh + self.home_adv - ra) / 100.0
        b, c1, c2 = self.link
        pa = _sig(c1 - b * d)
        pad = _sig(c2 - b * d)
        return float(1 - pad), float(pad - pa), float(pa)

    def _peek(self, team: str, date) -> float:
        r = self.ratings.get(team, self.new_team)
        last = self.last_seen.get(team)
        if last is not None and (date - last).days > 60:
            r = r + self.season_regress * (1500.0 - r)
        return r


def _sig(z):
    return 1.0 / (1.0 + np.exp(-z))
