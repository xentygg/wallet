"""Descarga y limpieza de datos históricos de football-data.co.uk.

Cada fila resultante es un partido con resultado y cuotas 1X2:
  - odds_*      : cuota "de apertura" (la que tomaríamos al apostar)
  - close_*     : cuota de cierre (justo antes del partido), para medir CLV
"""
from __future__ import annotations

import io
import urllib.request
from pathlib import Path

import pandas as pd

BASE_URL = "https://www.football-data.co.uk/mmz4281/{season}/{league}.csv"
CACHE_DIR = Path(__file__).resolve().parent.parent / "data" / "raw"

LEAGUES = {
    "E0": "Inglaterra - Premier League",
    "E1": "Inglaterra - Championship",
    "SP1": "España - LaLiga",
    "I1": "Italia - Serie A",
    "D1": "Alemania - Bundesliga",
    "F1": "Francia - Ligue 1",
    "N1": "Países Bajos - Eredivisie",
    "P1": "Portugal - Primeira Liga",
}

# Fuentes de cuotas: (apertura H, D, A), (cierre H, D, A)
PRICE_SOURCES = {
    "pinnacle": (("PSH", "PSD", "PSA"), ("PSCH", "PSCD", "PSCA")),
    "avg": (("AvgH", "AvgD", "AvgA"), ("AvgCH", "AvgCD", "AvgCA")),
    "max": (("MaxH", "MaxD", "MaxA"), ("MaxCH", "MaxCD", "MaxCA")),
    "b365": (("B365H", "B365D", "B365A"), ("B365CH", "B365CD", "B365CA")),
}
# El cierre de referencia para CLV siempre es Pinnacle (el mercado más eficiente),
# con respaldo en el promedio del mercado si falta.
CLOSING_REFERENCE = [("PSCH", "PSCD", "PSCA"), ("AvgCH", "AvgCD", "AvgCA")]


def season_codes(start: int, end: int) -> list[str]:
    """season_codes(2019, 2023) -> ['1920', '2021', '2122', '2223', '2324']."""
    return [f"{y % 100:02d}{(y + 1) % 100:02d}" for y in range(start, end + 1)]


def download_season(league: str, season: str, refresh: bool = False) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / f"{league}_{season}.csv"
    if path.exists() and not refresh:
        return path
    url = BASE_URL.format(season=season, league=league)
    req = urllib.request.Request(url, headers={"User-Agent": "betlab/0.1"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        path.write_bytes(resp.read())
    return path


def _read_csv(path: Path) -> pd.DataFrame:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "latin-1"):
        try:
            return pd.read_csv(io.StringIO(raw.decode(enc)), on_bad_lines="skip")
        except UnicodeDecodeError:
            continue
    raise ValueError(f"No se pudo leer {path}")


def _first_available(df: pd.DataFrame, options) -> pd.DataFrame | None:
    for cols in options:
        if all(c in df.columns for c in cols):
            return df[list(cols)].apply(pd.to_numeric, errors="coerce")
    return None


def tidy(df: pd.DataFrame, league: str, season: str, price: str = "pinnacle") -> pd.DataFrame:
    df = df.dropna(subset=["HomeTeam", "AwayTeam", "FTHG", "FTAG"]).copy()
    out = pd.DataFrame(
        {
            "league": league,
            "season": season,
            "date": pd.to_datetime(df["Date"], dayfirst=True, errors="coerce"),
            "home": df["HomeTeam"].str.strip(),
            "away": df["AwayTeam"].str.strip(),
            "hg": pd.to_numeric(df["FTHG"], errors="coerce"),
            "ag": pd.to_numeric(df["FTAG"], errors="coerce"),
        }
    )
    opening, closing = PRICE_SOURCES[price]
    # Si la fuente pedida no existe esa temporada, usar el promedio del mercado.
    o = _first_available(df, [opening, PRICE_SOURCES["avg"][0]])
    c = _first_available(df, [closing, PRICE_SOURCES["avg"][1]])
    ref = _first_available(df, CLOSING_REFERENCE)
    for name, block in (("odds", o), ("close", c), ("ref_close", ref)):
        for i, side in enumerate("HDA"):
            out[f"{name}_{side}"] = block.iloc[:, i].values if block is not None else float("nan")
    out = out.dropna(subset=["date", "hg", "ag"])
    out["hg"] = out["hg"].astype(int)
    out["ag"] = out["ag"].astype(int)
    out["result"] = (out["hg"] > out["ag"]).map({True: "H"}).fillna("")
    out.loc[out["hg"] == out["ag"], "result"] = "D"
    out.loc[out["hg"] < out["ag"], "result"] = "A"
    return out


def load(leagues, seasons, price: str = "pinnacle", refresh: bool = False) -> pd.DataFrame:
    frames = []
    for league in leagues:
        for season in seasons:
            try:
                path = download_season(league, season, refresh=refresh)
            except Exception as exc:  # temporada no disponible, red, etc.
                print(f"[aviso] {league} {season}: {exc}")
                continue
            frames.append(tidy(_read_csv(path), league, season, price))
    if not frames:
        raise RuntimeError("No se cargó ningún dato.")
    df = pd.concat(frames, ignore_index=True)
    return df.sort_values(["date", "league", "home"]).reset_index(drop=True)


FIXTURES_URL = "https://www.football-data.co.uk/fixtures.csv"


def current_season_start(today: pd.Timestamp | None = None) -> int:
    """Año de inicio de la temporada en curso (las ligas europeas arrancan en julio/agosto)."""
    today = today or pd.Timestamp.today()
    return today.year if today.month >= 7 else today.year - 1


def load_fixtures(leagues, price: str = "avg") -> pd.DataFrame:
    """Próximos partidos con cuotas actuales (football-data actualiza este archivo cada semana)."""
    req = urllib.request.Request(FIXTURES_URL, headers={"User-Agent": "betlab/0.1"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = resp.read().decode("utf-8-sig", errors="replace")
    df = pd.read_csv(io.StringIO(raw), on_bad_lines="skip")
    df = df[df["Div"].isin(leagues)].copy()
    out = pd.DataFrame(
        {
            "league": df["Div"],
            "date": pd.to_datetime(df["Date"], dayfirst=True, errors="coerce"),
            "time": df.get("Time", ""),
            "home": df["HomeTeam"].str.strip(),
            "away": df["AwayTeam"].str.strip(),
        }
    )
    opening = PRICE_SOURCES[price][0]
    o = _first_available(df, [opening, PRICE_SOURCES["avg"][0]])
    for i, side in enumerate("HDA"):
        out[f"odds_{side}"] = o.iloc[:, i].values if o is not None else float("nan")
    return out.dropna(subset=["date"]).reset_index(drop=True)
