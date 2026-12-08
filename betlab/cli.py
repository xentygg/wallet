"""Línea de comandos.

Ejemplos:
  python -m betlab backtest --leagues E0 SP1 --from-season 2018 --to-season 2024 --test-from 2021-08-01
  python -m betlab backtest --leagues E0 --consensus avg --min-edge 0.03 --staking kelly
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from . import backtest, data


def main(argv=None):
    ap = argparse.ArgumentParser(prog="betlab", description="Laboratorio de apuestas: backtest honesto")
    sub = ap.add_subparsers(dest="cmd", required=True)

    bt = sub.add_parser("backtest", help="Backtest walk-forward")
    bt.add_argument("--leagues", nargs="+", default=["E0"], help=f"Ligas: {', '.join(data.LEAGUES)}")
    bt.add_argument("--from-season", type=int, default=2017, help="Año de inicio de la primera temporada (entrenamiento)")
    bt.add_argument("--to-season", type=int, default=2024, help="Año de inicio de la última temporada")
    bt.add_argument("--test-from", default=None, help="Fecha desde la que se apuesta (por defecto: 2 temporadas de entrenamiento)")
    bt.add_argument("--price", choices=list(data.PRICE_SOURCES), default="pinnacle",
                    help="Cuota a la que se apuesta (pinnacle, avg, max, b365)")
    bt.add_argument("--analysts", nargs="+", default=["dixon_coles", "elo"])
    bt.add_argument("--consensus", choices=["all", "avg", "any"], default="all")
    bt.add_argument("--min-edge", type=float, default=0.05)
    bt.add_argument("--min-odds", type=float, default=1.5)
    bt.add_argument("--max-odds", type=float, default=6.0)
    bt.add_argument("--sides", default="HDA", help="Resultados permitidos, p.ej. HA para no apostar empates")
    bt.add_argument("--staking", choices=["flat", "kelly"], default="flat")
    bt.add_argument("--out", default="reports", help="Carpeta de salida")
    bt.add_argument("--refresh", action="store_true", help="Volver a descargar los CSV")

    pk = sub.add_parser("picks", help="Picks en papel para los próximos partidos")
    pk.add_argument("--leagues", nargs="+", default=["E0", "SP1", "I1", "D1", "F1"])
    pk.add_argument("--days", type=int, default=7, help="Ventana de días hacia adelante")
    pk.add_argument("--from-date", default=None, help="Fecha 'hoy' (por defecto, hoy)")
    pk.add_argument("--price", choices=["avg", "max", "b365"], default="avg")
    pk.add_argument("--consensus", choices=["all", "avg", "any"], default="all")
    pk.add_argument("--min-edge", type=float, default=0.05)
    pk.add_argument("--min-odds", type=float, default=1.5)
    pk.add_argument("--max-odds", type=float, default=6.0)
    pk.add_argument("--sides", default="HDA")
    pk.add_argument("--agents", action="store_true", help="Revisar candidatos con agentes de Claude")
    pk.add_argument("--personas", nargs="+", default=["noticias", "contexto", "abogado"])
    pk.add_argument("--max-reviews", type=int, default=5, help="Máximo de candidatos revisados por agentes")
    pk.add_argument("--dry-run", action="store_true", help="Mostrar lo que se enviaría a los agentes, sin llamar a la API")

    sub.add_parser("settle", help="Liquidar picks de partidos ya jugados")
    sub.add_parser("report", help="Resumen del registro en papel")

    args = ap.parse_args(argv)
    if args.cmd == "backtest":
        _backtest(args)
    elif args.cmd == "picks":
        _picks(args)
    elif args.cmd == "settle":
        from . import paper
        n = paper.settle(pd.Timestamp.today().normalize())
        print(f"Picks liquidados: {n}")
        print(paper.report().to_string())
    elif args.cmd == "report":
        from . import paper
        print(paper.report().to_string())


def _picks(args):
    from . import paper
    today = pd.Timestamp(args.from_date) if args.from_date else pd.Timestamp.today().normalize()
    cfg = backtest.Config(consensus=args.consensus, min_edge=args.min_edge, min_odds=args.min_odds,
                          max_odds=args.max_odds, sides=tuple(args.sides.upper()))
    new = paper.make_picks(args.leagues, args.price, cfg, today, days=args.days,
                           use_agents=args.agents, personas=args.personas,
                           max_reviews=args.max_reviews, dry_run=args.dry_run)
    if new.empty:
        print("Sin picks nuevos registrados.")
        return
    cols = ["date", "league", "home", "away", "pick", "odds", "p_quant", "edge_quant", "estado", "p_final"]
    print("\nPicks registrados en ledger/picks.csv:")
    print(new[cols].to_string(index=False))


def _backtest(args):
    seasons = data.season_codes(args.from_season, args.to_season)
    df = data.load(args.leagues, seasons, price=args.price, refresh=args.refresh)
    test_from = pd.Timestamp(args.test_from) if args.test_from else pd.Timestamp(f"{args.from_season + 2}-07-01")
    cfg = backtest.Config(
        analysts=args.analysts, consensus=args.consensus, min_edge=args.min_edge,
        min_odds=args.min_odds, max_odds=args.max_odds, sides=tuple(args.sides.upper()),
        staking=args.staking,
    )
    print(f"Partidos cargados: {len(df)} | apostando desde {test_from.date()} | cuota: {args.price}")
    res = backtest.run(df, test_from, cfg)
    summary = backtest.summarize(res)

    print("\n=== Calidad de predicción (log-loss, menor es mejor) ===")
    for k in ("partidos_evaluados", "logloss_modelo", "logloss_mercado_apertura", "logloss_mercado_cierre"):
        if k in summary:
            print(f"  {k:28s} {summary[k]:.4f}" if isinstance(summary[k], float) else f"  {k:28s} {summary[k]}")
    print("\n=== Resultado de las apuestas ===")
    for k, v in summary.items():
        if k.startswith(("logloss", "partidos")):
            continue
        print(f"  {k:28s} {v:.3f}" if isinstance(v, float) else f"  {k:28s} {v}")

    if not res.bets.empty:
        print("\n=== Por temporada ===")
        print(backtest.by_group(res, "season").to_string())
        print("\n=== Por tipo de pick ===")
        print(backtest.by_group(res, "pick").to_string())
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        path = out / "apuestas.csv"
        res.bets.to_csv(path, index=False)
        print(f"\nApuestas guardadas en {path}")
    print("\n" + _verdict(summary))


def _verdict(s: dict) -> str:
    if not s.get("apuestas"):
        return "Veredicto: el comité no encontró apuestas con estos filtros."
    msgs = []
    if s.get("logloss_modelo", 9) > s.get("logloss_mercado_cierre", 0):
        msgs.append("el mercado de cierre predice mejor que el modelo")
    if s["CLV_medio_%"] <= 0:
        msgs.append("CLV medio <= 0: en promedio tomas peores cuotas que el cierre")
    if s["p_valor_ROI>0"] > 0.05:
        msgs.append(f"el ROI no es estadísticamente distinto de 0 (p={s['p_valor_ROI>0']:.2f})")
    if not msgs:
        return "Veredicto: señales prometedoras (CLV positivo y ROI significativo). Validar con más datos y en papel."
    return "Veredicto: SIN ventaja demostrada — " + "; ".join(msgs) + "."


if __name__ == "__main__":
    main()
