#!/usr/bin/env python3
"""Registro de picks de NBA. Solo usa la biblioteca estándar."""
import argparse
import csv
import math
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ARCHIVO = Path(__file__).resolve().parent.parent / "datos" / "picks.csv"
CAMPOS = ["id", "fecha", "hora", "partido", "jugador", "mercado", "lado", "línea",
          "momio", "casa", "prob_estimada", "últimos5", "últimos10", "razones",
          "riesgos", "fuente", "apostado", "momio_cierre", "valor_final", "estado"]
MONTERREY = timezone(timedelta(hours=-6))  # sin horario de verano
MAX_APUESTA = 50  # pick individual
APUESTA_PARLAY = 500
CAMPOS_PARLAY = ["id", "fecha", "picks", "momio", "casa", "prob_estimada", "apostado",
                 "cobro", "estado"]
META = 100


# --- Validación de argumentos ---

def momio(texto):
    """Momio americano normalizado: '+100', '-135'."""
    if not re.fullmatch(r"[+-]?\d+", texto) or abs(int(texto)) < 100:
        raise argparse.ArgumentTypeError("usa momio americano, p. ej. -135 o +100")
    return f"{int(texto):+d}"


def numero(texto):
    try:
        valor = float(texto)
    except ValueError:
        valor = math.nan
    if not math.isfinite(valor) or valor < 0:
        raise argparse.ArgumentTypeError("debe ser un número de 0 en adelante")
    return f"{valor:g}"


def probabilidad(texto):
    valor = numero(texto)
    if not 0 < float(valor) < 1:
        raise argparse.ArgumentTypeError("debe estar entre 0 y 1, p. ej. 0.58")
    return valor


def apuesta(texto):
    valor = numero(texto)
    if float(valor) > MAX_APUESTA:
        raise argparse.ArgumentTypeError(f"el máximo es ${MAX_APUESTA} por pick")
    return valor


def conteo(total):
    def validar(texto):
        m = re.fullmatch(rf"(\d+)/{total}", texto)
        if not m or int(m[1]) > total:
            raise argparse.ArgumentTypeError(f"usa el formato n/{total}")
        return texto
    return validar


def con_formato(formato, ejemplo):
    def validar(texto):
        try:
            return datetime.strptime(texto, formato).strftime(formato)
        except ValueError:
            raise argparse.ArgumentTypeError(f"usa el formato {ejemplo}")
    return validar


# --- Cálculos ---

def decimal(m):
    m = int(m)
    return 1 + (m / 100 if m > 0 else 100 / -m)


def exigida(m):
    """Probabilidad de equilibrio del momio (incluye el margen de la casa)."""
    return 1 / decimal(m)


def wilson(aciertos, n, z=1.96):
    p = aciertos / n
    centro = p + z * z / (2 * n)
    margen = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    base = 1 + z * z / n
    return (centro - margen) / base, (centro + margen) / base


def ganancia(pick):
    """Ganancia por cada unidad apostada."""
    return {"ganado": decimal(pick["momio"]) - 1, "perdido": -1}.get(pick["estado"], 0)


# --- Datos ---

def leer(ruta, campos=CAMPOS):
    with open(ruta, encoding="utf-8-sig", newline="") as f:
        lector = csv.DictReader(f)
        if lector.fieldnames != campos:
            sys.exit(f"Error: las columnas de {ruta} no son las esperadas.")
        return list(lector)


def guardar(ruta, picks, campos=CAMPOS):
    temporal = f"{ruta}.tmp"
    with open(temporal, "w", encoding="utf-8", newline="") as f:
        escritor = csv.DictWriter(f, campos, lineterminator="\n")
        escritor.writeheader()
        escritor.writerows(picks)
    os.replace(temporal, ruta)


def ruta_parlays(args):
    return args.archivo.with_name("parlays.csv")


def leer_parlays(args):
    ruta = ruta_parlays(args)
    return leer(ruta, CAMPOS_PARLAY) if ruta.exists() else []


def buscar_pendiente(picks, id_):
    pick = next((p for p in picks if p["id"] == id_), None)
    if not pick:
        sys.exit(f"Error: no existe el pick {id_}.")
    if pick["estado"] != "pendiente":
        sys.exit(f"Error: el pick {id_} ya está cerrado ({pick['estado']}).")
    return pick


def ya_empezo(pick):
    inicio = datetime.strptime(f"{pick['fecha']} {pick['hora']}", "%Y-%m-%d %H:%M")
    return datetime.now(MONTERREY) >= inicio.replace(tzinfo=MONTERREY)


# --- Comandos ---

def cmd_momio(args):
    print(f"{args.valor} exige acertar {exigida(args.valor):.1%} para quedar a mano.")


def cmd_agregar(args):
    picks = leer(args.archivo)
    nuevo = {c: getattr(args, c, None) or "" for c in CAMPOS}
    nuevo["id"] = str(max((int(p["id"]) for p in picks), default=0) + 1)
    nuevo["estado"] = "pendiente"
    if ya_empezo(nuevo):
        sys.exit("Error: el partido ya empezó; no se registran picks tarde.")
    clave = ("fecha", "jugador", "mercado", "lado", "línea")
    if any(all(p[c] == nuevo[c] for c in clave) for p in picks):
        sys.exit("Error: ese pick ya está registrado.")
    guardar(args.archivo, picks + [nuevo])
    print(f"Pick {nuevo['id']} guardado.")
    ventaja = float(nuevo["prob_estimada"]) - exigida(nuevo["momio"])
    print(f"Exige {exigida(nuevo['momio']):.1%}; ventaja estimada {ventaja * 100:+.1f} puntos.")
    if ventaja <= 0:
        print("Sin ventaja: no apostar.")


def cmd_estimar(args):
    picks = leer(args.archivo)
    pick = buscar_pendiente(picks, args.id)
    if pick["prob_estimada"]:
        sys.exit("Error: la probabilidad ya está registrada y no se cambia.")
    if ya_empezo(pick):
        sys.exit("Error: el partido ya empezó; ya no se puede estimar.")
    pick["prob_estimada"] = args.prob
    guardar(args.archivo, picks)
    print(f"Pick {args.id}: estimada {float(args.prob):.1%}, exige {exigida(pick['momio']):.1%}.")


def cmd_cerrar(args):
    picks = leer(args.archivo)
    pick = buscar_pendiente(picks, args.id)
    if args.anulado:
        pick["estado"] = "anulado"
    else:
        if not ya_empezo(pick):
            sys.exit("Error: el partido todavía no empieza.")
        diferencia = float(args.valor) - float(pick["línea"])
        if pick["lado"] == "menos":
            diferencia = -diferencia
        pick["valor_final"] = args.valor
        pick["estado"] = ("ganado" if diferencia > 0 else
                          "perdido" if diferencia < 0 else "push")
    pick["momio_cierre"] = args.momio_cierre or ""
    guardar(args.archivo, picks)
    print(f"Pick {args.id} cerrado: {pick['estado']}.")


def cmd_pendientes(args):
    picks = [p for p in leer(args.archivo) if p["estado"] == "pendiente"]
    print(f"Pendientes: {len(picks)}")
    for p in sorted(picks, key=lambda p: (p["fecha"], p["hora"])):
        prob = f"{float(p['prob_estimada']):.1%}" if p["prob_estimada"] else "falta"
        print(f"  {p['id']}. {p['fecha']} {p['hora']} {p['partido']} | {p['jugador']} "
              f"{p['lado']} de {p['línea']} {p['mercado']} {p['momio']} | "
              f"exige {exigida(p['momio']):.1%}, estimada {prob} | ${p['apostado']}")


def cmd_parlay(args):
    picks = {p["id"]: p for p in leer(args.archivo)}
    if len(args.ids) < 2 or len(set(args.ids)) != len(args.ids):
        sys.exit("Error: usa al menos 2 picks distintos.")
    for i in args.ids:
        if i not in picks:
            sys.exit(f"Error: no existe el pick {i}.")
        if picks[i]["estado"] != "pendiente" or ya_empezo(picks[i]):
            sys.exit(f"Error: el pick {i} ya empezó o está cerrado.")
        if not picks[i]["prob_estimada"]:
            sys.exit(f"Error: falta la probabilidad del pick {i}.")
    selecciones = [picks[i] for i in args.ids]
    prob = math.prod(float(p["prob_estimada"]) for p in selecciones)
    ventaja = prob - exigida(args.momio)
    print(f"Probabilidad conjunta {prob:.1%}; el momio exige {exigida(args.momio):.1%} "
          f"({ventaja * 100:+.1f} puntos).")
    if len({(p["fecha"], p["partido"]) for p in selecciones}) < len(selecciones):
        print("Aviso: hay selecciones del mismo partido; multiplicar es solo una aproximación.")
    if ventaja <= 0:
        print("Sin ventaja: no apostar.")
    if args.solo_calcular:
        return
    parlays = leer_parlays(args)
    id_ = str(max((int(p["id"]) for p in parlays), default=0) + 1)
    parlays.append({"id": id_, "fecha": min(p["fecha"] for p in selecciones),
                    "picks": "+".join(args.ids), "momio": args.momio, "casa": args.casa,
                    "prob_estimada": f"{prob:.4f}", "apostado": args.apostado,
                    "cobro": "", "estado": "pendiente"})
    guardar(ruta_parlays(args), parlays, CAMPOS_PARLAY)
    print(f"Parlay {id_} guardado: ${args.apostado}.")


def cmd_cerrar_parlay(args):
    parlays = leer_parlays(args)
    parlay = buscar_pendiente(parlays, args.id)
    picks = {p["id"]: p for p in leer(args.archivo)}
    estados = [picks[i]["estado"] for i in parlay["picks"].split("+")]
    cobro, apostado = float(args.cobro), float(parlay["apostado"])
    if cobro == 0 and "perdido" not in estados:
        sys.exit("Error: cierra primero el pick que perdió.")
    if cobro > 0 and ("perdido" in estados or "pendiente" in estados):
        sys.exit("Error: hay picks perdidos o pendientes; revisa antes de registrar un cobro.")
    parlay["cobro"] = args.cobro
    parlay["estado"] = ("perdido" if cobro < apostado else
                        "ganado" if cobro > apostado else "push")
    guardar(ruta_parlays(args), parlays, CAMPOS_PARLAY)
    print(f"Parlay {args.id} cerrado: {parlay['estado']}, neto ${cobro - apostado:+,.2f}.")


def resumen_parlays(parlays):
    cerrados = [p for p in parlays if p["estado"] in ("ganado", "perdido")]
    n = len(cerrados)
    print(f"PARLAYS: {n} cerrados, {sum(p['estado'] == 'pendiente' for p in parlays)} pendientes")
    if not n:
        return
    aciertos = sum(p["estado"] == "ganado" for p in cerrados)
    exige = sum(exigida(p["momio"]) for p in cerrados) / n
    estimada = sum(float(p["prob_estimada"]) for p in cerrados) / n
    bajo, alto = wilson(aciertos, n)
    total = sum(float(p["apostado"]) for p in cerrados)
    neto = sum(float(p["cobro"]) for p in cerrados) - total
    print(f"Aciertos: {aciertos}/{n} = {aciertos / n:.1%} (rango 95%: {bajo:.1%} a {alto:.1%}); "
          f"los momios exigían {exige:.1%} y se estimó {estimada:.1%}")
    print(f"Dinero: ${total:,.2f} apostados, ${neto:+,.2f} netos, rendimiento {neto / total:+.1%}")
    if n < META:
        print(f"Muestra insuficiente: {n}/{META} parlays.")
    elif neto < 0:
        print("EVALUACIÓN: los parlays van perdiendo. Recomendación: parar o cambiar el método.")
    elif bajo > exige:
        print("EVALUACIÓN: resultado favorable en parlays. No es garantía.")
    else:
        print("EVALUACIÓN: no van perdiendo, pero puede ser suerte.")


def cmd_resumen(args):
    resumen_picks(args)
    print()
    resumen_parlays(leer_parlays(args))


def resumen_picks(args):
    picks = leer(args.archivo)
    cuenta = {e: sum(p["estado"] == e for p in picks)
              for e in ("pendiente", "ganado", "perdido", "push", "anulado")}
    print("Estados: " + ", ".join(f"{e} {n}" for e, n in cuenta.items()))
    # Los push y anulados devuelven la apuesta: no cuentan para aciertos ni rendimiento.
    cerrados = [p for p in picks if p["estado"] in ("ganado", "perdido")]
    n = len(cerrados)
    if not n:
        print("Aún no hay picks ganados o perdidos que evaluar.")
        return

    aciertos = cuenta["ganado"]
    exige = sum(exigida(p["momio"]) for p in cerrados) / n
    bajo, alto = wilson(aciertos, n)
    unidades = sum(ganancia(p) for p in cerrados)
    print(f"Aciertos: {aciertos}/{n} = {aciertos / n:.1%}; los momios exigían {exige:.1%} "
          f"({(aciertos / n - exige) * 100:+.1f} puntos)")
    print(f"Rango de confianza 95%: {bajo:.1%} a {alto:.1%}")
    print(f"Rendimiento a apuesta fija: {unidades / n:+.1%} ({unidades:+.2f} unidades; "
          f"${unidades * MAX_APUESTA:+,.2f} si todas fueran de ${MAX_APUESTA})")

    con_prob = [p for p in cerrados if p["prob_estimada"]]
    if con_prob:
        k = len(con_prob)
        media = sum(float(p["prob_estimada"]) for p in con_prob) / k
        real = sum(p["estado"] == "ganado" for p in con_prob) / k
        print(f"Estimaciones ({k} picks): media {media:.1%}, aciertos reales {real:.1%}")

    con_cierre = [p for p in cerrados if p["momio_cierre"]]
    if con_cierre:
        k = len(con_cierre)
        mejoras = [decimal(p["momio"]) / decimal(p["momio_cierre"]) - 1 for p in con_cierre]
        print(f"Contra el cierre ({k} picks): {sum(mejoras) / k:+.1%} de pago en promedio; "
              f"mejor que el cierre en {sum(m > 0 for m in mejoras)}/{k}")
    else:
        print("Contra el cierre: sin momios de cierre.")

    reales = [p for p in cerrados if float(p["apostado"] or 0) > 0]
    total = sum(float(p["apostado"]) for p in reales)
    neto = sum(float(p["apostado"]) * ganancia(p) for p in reales)
    print(f"Dinero real: {len(reales)} picks, ${total:,.2f} apostados, ${neto:+,.2f} netos")

    if n < META:
        print(f"Muestra insuficiente: {n}/{META} picks. Todavía no demuestra nada.")
    elif unidades < 0:
        print("EVALUACIÓN: el método va perdiendo. Recomendación: parar o cambiarlo.")
    elif bajo > exige:
        print("EVALUACIÓN: resultado favorable; todo el rango supera lo exigido. No es garantía.")
    else:
        print("EVALUACIÓN: no va perdiendo, pero puede ser suerte. Ventaja no demostrada.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archivo", type=Path, default=ARCHIVO, help="CSV a usar")
    sub = parser.add_subparsers(dest="comando", required=True)

    s = sub.add_parser("momio", help="probabilidad que exige un momio")
    s.add_argument("valor", type=momio)
    s.set_defaults(func=cmd_momio)

    s = sub.add_parser("agregar", help="guardar un pick nuevo")
    s.add_argument("--fecha", required=True, type=con_formato("%Y-%m-%d", "AAAA-MM-DD"))
    s.add_argument("--hora", required=True, type=con_formato("%H:%M", "HH:MM"),
                   help="hora de Monterrey")
    for campo in ("partido", "jugador", "mercado", "razones", "riesgos", "fuente"):
        s.add_argument(f"--{campo}", required=True)
    s.add_argument("--lado", required=True, choices=["más", "menos"])
    s.add_argument("--linea", dest="línea", required=True, type=numero)
    s.add_argument("--momio", required=True, type=momio)
    s.add_argument("--casa", default="Playdoit")
    s.add_argument("--prob", dest="prob_estimada", required=True, type=probabilidad)
    s.add_argument("--ultimos5", dest="últimos5", type=conteo(5))
    s.add_argument("--ultimos10", dest="últimos10", type=conteo(10))
    s.add_argument("--apostado", default="0", type=apuesta, help="MXN; 0 = sin dinero")
    s.set_defaults(func=cmd_agregar)

    s = sub.add_parser("estimar", help="poner la probabilidad que falta (una sola vez)")
    s.add_argument("id")
    s.add_argument("prob", type=probabilidad)
    s.set_defaults(func=cmd_estimar)

    s = sub.add_parser("cerrar", help="cerrar un pick")
    s.add_argument("id")
    grupo = s.add_mutually_exclusive_group(required=True)
    grupo.add_argument("--valor", type=numero, help="resultado final del jugador")
    grupo.add_argument("--anulado", action="store_true")
    s.add_argument("--momio-cierre", type=momio)
    s.set_defaults(func=cmd_cerrar)

    s = sub.add_parser("parlay", help="calcular y guardar un parlay de picks ya registrados")
    s.add_argument("ids", nargs="+")
    s.add_argument("--momio", required=True, type=momio, help="momio total del boleto")
    s.add_argument("--casa", default="Playdoit")
    s.add_argument("--solo-calcular", action="store_true")
    s.set_defaults(func=cmd_parlay, apostado=str(APUESTA_PARLAY))

    s = sub.add_parser("cerrar-parlay", help="cerrar un parlay")
    s.add_argument("id")
    s.add_argument("--cobro", required=True, type=numero, help="total cobrado; 0 si perdió")
    s.set_defaults(func=cmd_cerrar_parlay)

    sub.add_parser("pendientes").set_defaults(func=cmd_pendientes)
    sub.add_parser("resumen").set_defaults(func=cmd_resumen)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
