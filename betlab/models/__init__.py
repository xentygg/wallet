from .base import Analyst
from .dixon_coles import DixonColes
from .elo import Elo

ANALYSTS = {"dixon_coles": DixonColes, "elo": Elo}

__all__ = ["Analyst", "DixonColes", "Elo", "ANALYSTS"]
