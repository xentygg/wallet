"""Utilidades de mercado: quitar el margen (vig), Kelly, log-loss."""
from __future__ import annotations

import numpy as np


def devig(odds_h, odds_d, odds_a):
    """Probabilidades 'justas' del mercado normalizando 1/cuota (método proporcional)."""
    inv = np.stack([1 / np.asarray(odds_h, float), 1 / np.asarray(odds_d, float),
                    1 / np.asarray(odds_a, float)], axis=-1)
    return inv / inv.sum(axis=-1, keepdims=True)


def overround(odds_h, odds_d, odds_a):
    return 1 / np.asarray(odds_h) + 1 / np.asarray(odds_d) + 1 / np.asarray(odds_a) - 1


def kelly_fraction(p: float, odds: float) -> float:
    """Fracción de Kelly completa para una apuesta con probabilidad p y cuota decimal odds."""
    b = odds - 1.0
    if b <= 0:
        return 0.0
    return max(0.0, (p * odds - 1.0) / b)


def log_loss(probs: np.ndarray, outcome_idx: np.ndarray) -> float:
    p = np.clip(probs[np.arange(len(outcome_idx)), outcome_idx], 1e-12, 1)
    return float(-np.mean(np.log(p)))
