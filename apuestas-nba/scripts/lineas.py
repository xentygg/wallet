#!/usr/bin/env python3
"""Lee las líneas de jugadores de NBA del día y las cruza con sus juegos.

Fuentes públicas, sin cuenta: ESPN (momios de DraftKings, juegos y lesiones) y Kalshi.
No son líneas de Playdoit. Solo usa la biblioteca estándar.
"""
import argparse
import csv
import json
import re
import statistics
import sys
import time
import unicodedata
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path

from registro import exigida

MONTERREY = timezone(timedelta(hours=-6))
SITIO = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
NUCLEO = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba"
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
DRAFTKINGS = 100
CARPETA = Path(__file__).resolve().parent.parent / "datos" / "lineas"

# id de ESPN: (mercado, estadísticas que suma, serie de Kalshi)
MERCADOS = {
    "1": ("puntos", ("pts",), "KXNBAPTS"),
    "2": ("asistencias", ("ast",), "KXNBAAST"),
    "3": ("rebotes", ("reb",), "KXNBAREB"),
    "4": ("triples", ("tri",), "KXNBA3PT"),
    "223": ("tapones", ("blk",), "KXNBABLK"),  # solo alternativas
    "87": ("puntos+asistencias", ("pts", "ast"), "KXNBAPA"),
    "88": ("puntos+rebotes", ("pts", "reb"), "KXNBAPR"),
    "89": ("rebotes+asistencias", ("reb", "ast"), "KXNBARA"),
    "90": ("puntos+rebotes+asistencias", ("pts", "reb", "ast"), "KXNBAPRA"),
}
# Líneas alternativas ("10+ rebotes"): id de ESPN -> id del mercado. Solo traen el lado "más".
ALTERNATIVAS = {"218": "1", "219": "2", "220": "3", "221": "4", "223": "223",
                "226": "87", "227": "88", "327": "89", "225": "90"}
COLUMNAS = ["hora", "partido", "jugador", "estado", "bajas", "mercado", "lado", "línea", "momio",
            "exige", "sin_margen", "kalshi", "temporada", "últimos15", "últimos10",
            "últimos5", "mediana", "minutos10", "diferencia", "actualizado"]


def bajar(url):
    pedido = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for intento in range(4):
        try:
            with urllib.request.urlopen(pedido, timeout=20) as r:
                return r.read().decode("utf-8")
        except OSError as error:
            ultimo = error
            time.sleep(2 ** intento)  # p. ej. 429: demasiadas consultas
    raise RuntimeError(f"{url}: {ultimo}")


def bajar_json(url):
    return json.loads(bajar(url))


def normal(nombre):
    texto = unicodedata.normalize("NFKD", nombre).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z ]", "", re.sub(r"\b(jr|sr|ii|iii|iv)\b\.?", "", texto)).strip()


# --- Juegos anteriores ---

class Tablas(HTMLParser):
    def __init__(self):
        super().__init__()
        self.filas, self.fila, self.celda = [], None, None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.fila = []
        elif tag in ("td", "th") and self.fila is not None:
            self.celda = ""

    def handle_data(self, data):
        if self.celda is not None:
            self.celda += data + " "

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.celda is not None:
            self.fila.append(" ".join(self.celda.split()))
            self.celda = None
        elif tag == "tr" and self.fila is not None:
            self.filas.append(self.fila)
            self.fila = None


def juegos(atleta):
    """Juegos de temporada regular y Copa, del más reciente al más antiguo."""
    lector = Tablas()
    lector.feed(bajar(f"https://www.espn.com/nba/player/gamelog/_/id/{atleta}"))
    lista = []
    for fila in lector.filas:
        if fila and fila[0] == "Regular Season Stats":
            return lista  # lo que sigue es pretemporada
        if len(fila) == 17 and re.match(r"[A-Z][a-z]{2} \d+/\d+$", fila[0]):
            # El marcador trae primero al ganador: "W 115-93", "L 94-84", "W 121-111 OT".
            ganador, perdedor = map(int, fila[2].split()[1].split("-"))
            margen = (ganador - perdedor) * (1 if fila[2][0] == "W" else -1)
            lista.append({"fecha": fila[0].split()[1], "rival": fila[1], "margen": margen,
                          "min": int(fila[3]), "tri": int(fila[6].split("-")[0]),
                          "reb": int(fila[10]), "ast": int(fila[11]),
                          "blk": int(fila[12]), "pts": int(fila[16])})
    return []  # sin resumen de temporada regular no es seguro usar las filas


# --- Líneas ---

def props(evento, alternativas):
    """Da (atleta, mercado, línea, [momio más, momio menos], actualizado)."""
    base = f"{NUCLEO}/events/{evento}/competitions/{evento}/odds/{DRAFTKINGS}/propBets?limit=1000"
    primera = bajar_json(base)
    items = primera.get("items", [])
    for pagina in range(2, primera.get("pageCount", 1) + 1):
        items += bajar_json(f"{base}&page={pagina}").get("items", [])
    grupos = {}
    for item in items:
        ref = re.search(r"/athletes/(\d+)", item.get("athlete", {}).get("$ref", ""))
        if alternativas:
            meta = re.fullmatch(r"(\d+)\+", item["odds"].get("total", {}).get("value", ""))
            momio = item["odds"].get("american", {}).get("value", "")
            if (ref and meta and item["type"]["id"] in ALTERNATIVAS
                    and re.fullmatch(r"[+-]\d+", momio)):
                yield (ref[1], ALTERNATIVAS[item["type"]["id"]], int(meta[1]) - 0.5,
                       [momio], item["lastUpdated"])
            continue
        if ref and item["type"]["id"] in MERCADOS:
            grupos.setdefault((ref[1], item["type"]["id"]), []).append(item)
    for (atleta, tipo), par in grupos.items():
        try:
            lineas = {float(i["odds"]["total"]["value"]) for i in par}
            momios = [f"{int(i['odds']['american']['value']):+d}" for i in par]
        except (KeyError, ValueError):
            continue
        # ESPN no etiqueta los lados: el primero es "más". kalshi_coincide() lo comprueba.
        if len(par) == 2 and len(lineas) == 1:
            yield atleta, tipo, lineas.pop(), momios, min(i["lastUpdated"] for i in par)


def kalshi(fecha):
    """{(mercado, jugador, línea): probabilidad media entre compra y venta}"""
    clave = fecha.strftime("%y%b%d").upper()
    precios = {}
    for mercado, _, serie in MERCADOS.values():
        cursor = ""
        while True:
            time.sleep(0.8)  # Kalshi limita la frecuencia de consultas
            try:
                d = bajar_json(f"{KALSHI}/markets?series_ticker={serie}&status=open&limit=1000"
                               f"&cursor={cursor}")
            except RuntimeError as error:
                # Si ya limitó, insistir con los demás mercados solo alarga la espera.
                print(f"Aviso: Kalshi incompleto desde {mercado} ({error}).", file=sys.stderr)
                return precios
            for m in d["markets"]:
                compra, venta = float(m["yes_bid_dollars"]), float(m["yes_ask_dollars"])
                # Un margen amplio entre compra y venta no dice nada útil.
                if f"-{clave}" in m["event_ticker"] and compra > 0 and venta - compra <= 0.05:
                    nombre = normal(m["title"].split(":")[0])
                    precios[mercado, nombre, float(m["floor_strike"])] = (compra + venta) / 2
            cursor = d.get("cursor")
            if not cursor:
                break
    return precios


def kalshi_coincide(filas):
    """Comprueba que 'más' y 'menos' no estén invertidos."""
    pares = [(f["sin_margen"], f["kalshi"]) for f in filas
             if f["lado"] == "más" and None not in (f["kalshi"], f["sin_margen"])]
    directo = sum(abs(a - k) for a, k in pares)
    invertido = sum(abs(1 - a - k) for a, k in pares)
    return len(pares), directo < invertido


# --- Armado ---

def frecuencia(valores, linea, lado):
    aciertos = sum(v > linea if lado == "más" else v < linea for v in valores)
    return aciertos, len(valores)


def reunir(fecha, partido, alternativas=False):
    eventos = []
    for e in bajar_json(f"{SITIO}/scoreboard?dates={fecha:%Y%m%d}")["events"]:
        if e["status"]["type"]["state"] != "pre":
            continue  # las líneas en vivo no se comparan con juegos completos
        if partido and partido.upper() not in e["shortName"].upper():
            continue
        eventos.append(e)
    if not eventos:
        sys.exit("No hay partidos por empezar con ese filtro.")

    equipos = {c["team"]["id"] for e in eventos for c in e["competitions"][0]["competitors"]}
    with ThreadPoolExecutor(8) as hilos:
        planteles = list(hilos.map(lambda i: bajar_json(f"{SITIO}/teams/{i}/roster"), equipos))
        nombres = {a["id"]: a["displayName"] for p in planteles for a in p["athletes"]}
        equipo = {a["id"]: p["team"]["id"] for p in planteles for a in p["athletes"]}
        lesiones = {i["athlete"]["displayName"]: i["status"]
                    for t in bajar_json(f"{SITIO}/injuries")["injuries"] for i in t["injuries"]}
        # Bajas entre quienes sí juegan con regularidad no se pueden saber aquí: se cuentan todas.
        bajas = {p["team"]["id"]: sum(a["displayName"] in lesiones for a in p["athletes"])
                 for p in planteles}
        lineas = [(e, *p) for e, lista in
                  zip(eventos, hilos.map(lambda e: list(props(e["id"], alternativas)), eventos)) for p in lista]
        atletas = sorted({l[1] for l in lineas})
        historial = dict(zip(atletas, hilos.map(juegos, atletas)))
    mercado_kalshi = kalshi(fecha)

    filas = []
    for e, atleta, tipo, linea, momios, actualizado in lineas:
        mercado, partes, _ = MERCADOS[tipo]
        nombre = nombres.get(atleta, f"id {atleta}")
        valores = [sum(j[p] for p in partes) for j in historial[atleta]]
        exigidas = [exigida(m) for m in momios]
        precio = mercado_kalshi.get((mercado, normal(nombre), linea))
        inicio = datetime.fromisoformat(e["date"].replace("Z", "+00:00")).astimezone(MONTERREY)
        for lado, momio, exige in zip(("más", "menos"), momios, exigidas):
            aciertos, total = frecuencia(valores, linea, lado)
            filas.append({
                "hora": f"{inicio:%H:%M}", "partido": e["shortName"], "jugador": nombre,
                "estado": lesiones.get(nombre, ""),
                "bajas": bajas.get(equipo.get(atleta), ""), "mercado": mercado, "lado": lado,
                "línea": linea, "momio": momio, "exige": exige,
                "sin_margen": exige / sum(exigidas) if len(exigidas) == 2 else None,
                "kalshi": None if precio is None else precio if lado == "más" else 1 - precio,
                "temporada": f"{aciertos}/{total}",
                **{f"últimos{n}": "%d/%d" % frecuencia(valores[:n], linea, lado)
                   for n in (15, 10, 5)},
                "mediana": statistics.median(valores) if valores else None,
                "minutos10": (statistics.mean(j["min"] for j in historial[atleta][:10])
                              if valores else None),
                # La peor de las tres ventanas: exige constancia, no solo una racha.
                "diferencia": (min(a / n for a, n in (frecuencia(valores[:k], linea, lado)
                                                      for k in (total, 15, 10))) - exige
                               if total else None),
                "actualizado": actualizado,
            })
    return filas


def pct(valor):
    return "  - " if valor is None else f"{valor:4.0%}"


def main():
    hoy = datetime.now(MONTERREY).date()
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--fecha", type=lambda t: datetime.strptime(t, "%Y-%m-%d").date(),
                   default=hoy, help="AAAA-MM-DD; hoy por omisión")
    p.add_argument("--partido", help="abreviatura de un equipo, p. ej. HOU")
    p.add_argument("--jugador", help="parte del nombre")
    p.add_argument("--mercado", choices=[m[0] for m in MERCADOS.values()])
    p.add_argument("--alternativas", action="store_true",
                   help="escaleras tipo 10+ rebotes, en vez de las líneas principales")
    p.add_argument("--momio-min", type=int, default=-400,
                   help="con --alternativas, omitir favoritos más caros que esto")
    p.add_argument("--min-juegos", type=int, default=15)
    p.add_argument("--max-bajas", type=int,
                   help="omitir equipos con más lesionados que esto (cambian los roles)")
    p.add_argument("--top", type=int, default=25, help="0 = todas")
    p.add_argument("--guardar", action="store_true", help="guardar todas en datos/lineas/")
    args = p.parse_args()

    filas = reunir(args.fecha, args.partido, args.alternativas)
    comparados, bien = kalshi_coincide(filas)
    if comparados and not bien:
        sys.exit("Error: 'más' y 'menos' parecen invertidos en la fuente; no uses estas líneas.")
    total = len(filas) if args.alternativas else len(filas) // 2
    print(f"{total} líneas {'alternativas ' if args.alternativas else ''}de {len({f['jugador'] for f in filas})} jugadores en "
          f"{len({f['partido'] for f in filas})} partidos (DraftKings, no Playdoit).")
    if not args.alternativas:
        print(f"Lados comprobados contra Kalshi en {comparados} líneas." if comparados else
              "AVISO: no se pudo comprobar cuál lado es 'más' y cuál 'menos'.")

    if args.guardar:
        CARPETA.mkdir(parents=True, exist_ok=True)
        sufijo = "_alternativas" if args.alternativas else ""
        ruta = CARPETA / f"{args.fecha}_{datetime.now(MONTERREY):%H%M}{sufijo}.csv"
        with open(ruta, "w", encoding="utf-8", newline="") as f:
            escritor = csv.DictWriter(f, COLUMNAS, lineterminator="\n")
            escritor.writeheader()
            escritor.writerows({c: round(v, 4) if isinstance(v, float) else v
                                for c, v in fila.items()} for fila in filas)
        print(f"Guardadas en {ruta}")

    ver = [f for f in filas
           if int(f["temporada"].split("/")[1]) >= args.min_juegos
           and (not args.jugador or normal(args.jugador) in normal(f["jugador"]))
           and (not args.mercado or f["mercado"] == args.mercado)
           and (args.jugador or args.max_bajas is None or (f["bajas"] or 0) <= args.max_bajas)]
    if args.alternativas:
        ver = [f for f in ver if f["exige"] <= exigida(args.momio_min)]
    ver.sort(key=lambda f: -f["diferencia"])
    if args.alternativas and args.jugador:
        orden = [m[0] for m in MERCADOS.values()]
        ver.sort(key=lambda f: (f["jugador"], orden.index(f["mercado"]), f["línea"]))
        for f in ver[:args.top or None]:
            print(f"{f['jugador']}: {f['línea'] + 0.5:g}+ {f['mercado']} {f['momio']:>6} | "
                  f"exige {pct(f['exige'])} | Kalshi {pct(f['kalshi'])} | temp {f['temporada']}, "
                  f"15: {f['últimos15']}, 10: {f['últimos10']}, 5: {f['últimos5']}")
        return
    print("\nOrden: la peor frecuencia entre temporada, 15 y 10 juegos, menos lo que exige el "
          "momio.\nEs un filtro para decidir qué revisar, NO una probabilidad: no considera "
          "minutos, rival\nni cambios de rol. Con muchas bajas en el equipo, el historial engaña.\n")
    for f in ver[:args.top or None]:
        estado = f" [{f['estado']}]" if f["estado"] else ""
        print(f"{f['hora']} {f['partido']:<10} {f['jugador']}{estado}: {f['lado']} de "
              f"{f['línea']:g} {f['mercado']} {f['momio']}\n"
              f"      exige {pct(f['exige'])} | mercado {pct(f['sin_margen'])} | "
              f"Kalshi {pct(f['kalshi'])} | temp {f['temporada']}, "
              f"15: {f['últimos15']}, 10: {f['últimos10']}, 5: {f['últimos5']} | "
              f"mediana {f['mediana']:g} | {f['minutos10']:.0f} min | "
              f"bajas del equipo {f['bajas']}")


if __name__ == "__main__":
    main()
