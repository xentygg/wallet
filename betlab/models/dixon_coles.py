"""Modelo Dixon-Coles (Poisson bivariado con corrección para marcadores bajos).

Cada equipo tiene un parámetro de ataque y otro de defensa; hay una ventaja de
local y un parámetro rho que corrige la frecuencia de 0-0, 1-0, 0-1 y 1-1.
Los partidos se ponderan con decaimiento exponencial: lo reciente pesa más.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.stats import poisson

from .base import Analyst


class DixonColes(Analyst):
    name = "dixon_coles"

    def __init__(self, xi: float = 0.0019, min_matches: int = 6, max_goals: int = 10):
        self.xi = xi  # decaimiento por día (0.0019 ~ vida media de 1 año)
        self.min_matches = min_matches
        self.max_goals = max_goals
        self._x0 = None
        self.teams: list[str] = []

    def fit(self, history: pd.DataFrame, as_of: pd.Timestamp) -> None:
        h = history[history["date"] < as_of]
        counts = pd.concat([h["home"], h["away"]]).value_counts()
        self.teams = sorted(counts.index)
        self.n_matches = counts.to_dict()
        idx = {t: i for i, t in enumerate(self.teams)}
        n = len(self.teams)
        hi = h["home"].map(idx).to_numpy()
        ai = h["away"].map(idx).to_numpy()
        x = h["hg"].to_numpy()
        y = h["ag"].to_numpy()
        days = (as_of - h["date"]).dt.days.to_numpy()
        w = np.exp(-self.xi * days)

        lx = np.vectorize(_log_fact)(x)
        ly = np.vectorize(_log_fact)(y)
        m00 = (x == 0) & (y == 0)
        m01 = (x == 0) & (y == 1)
        m10 = (x == 1) & (y == 0)
        m11 = (x == 1) & (y == 1)

        def nll(p):
            att = p[:n] - p[:n].mean()
            dfn = p[n : 2 * n]
            home, rho = p[2 * n], p[2 * n + 1]
            lam = np.exp(att[hi] + dfn[ai] + home)
            mu = np.exp(att[ai] + dfn[hi])
            tau = np.ones_like(lam)
            tau[m00] = 1 - lam[m00] * mu[m00] * rho
            tau[m01] = 1 + lam[m01] * rho
            tau[m10] = 1 + mu[m10] * rho
            tau[m11] = 1 - rho
            tau = np.clip(tau, 1e-10, None)
            ll = np.log(tau) + x * np.log(lam) - lam - lx + y * np.log(mu) - mu - ly
            return -np.sum(w * ll) + 1e-3 * np.sum(p[: 2 * n] ** 2)

        x0 = np.concatenate([np.zeros(2 * n), [0.25, -0.05]])
        if self._x0 is not None and len(self._x0[0]) == n and self._x0[0] == self.teams:
            x0 = self._x0[1]
        bounds = [(None, None)] * (2 * n) + [(-1, 1), (-0.2, 0.2)]
        res = minimize(nll, x0, method="L-BFGS-B", bounds=bounds)
        self._x0 = (self.teams, res.x)
        p = res.x
        self.attack = dict(zip(self.teams, p[:n] - p[:n].mean()))
        self.defence = dict(zip(self.teams, p[n : 2 * n]))
        self.home_adv, self.rho = p[2 * n], p[2 * n + 1]

    def score_matrix(self, home: str, away: str) -> np.ndarray | None:
        if min(self.n_matches.get(home, 0), self.n_matches.get(away, 0)) < self.min_matches:
            return None
        lam = np.exp(self.attack[home] + self.defence[away] + self.home_adv)
        mu = np.exp(self.attack[away] + self.defence[home])
        g = np.arange(self.max_goals + 1)
        m = np.outer(poisson.pmf(g, lam), poisson.pmf(g, mu))
        m[0, 0] *= 1 - lam * mu * self.rho
        m[0, 1] *= 1 + lam * self.rho
        m[1, 0] *= 1 + mu * self.rho
        m[1, 1] *= 1 - self.rho
        return m / m.sum()

    def predict_one(self, home: str, away: str):
        m = self.score_matrix(home, away)
        if m is None:
            return None
        return float(np.tril(m, -1).sum()), float(np.trace(m)), float(np.triu(m, 1).sum())


def _log_fact(k: int) -> float:
    return float(np.sum(np.log(np.arange(1, k + 1)))) if k > 1 else 0.0
