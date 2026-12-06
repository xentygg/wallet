"""Interfaz común de los "analistas".

Un analista mira solo el pasado (partidos con fecha < as_of), y para cada partido
nuevo devuelve probabilidades (local, empate, visitante) o None si no tiene
información suficiente para opinar.
"""
from __future__ import annotations

import pandas as pd


class Analyst:
    name = "analyst"

    def fit(self, history: pd.DataFrame, as_of: pd.Timestamp) -> None:  # pragma: no cover
        raise NotImplementedError

    def predict_one(self, home: str, away: str):  # pragma: no cover
        raise NotImplementedError

    def predict(self, matches: pd.DataFrame) -> pd.DataFrame:
        rows = []
        for home, away in zip(matches["home"], matches["away"]):
            p = self.predict_one(home, away)
            rows.append(p if p is not None else (float("nan"),) * 3)
        return pd.DataFrame(rows, columns=["pH", "pD", "pA"], index=matches.index)
