#!/usr/bin/env python3
"""Gráfica de un jugador contra una línea: últimos juegos, paliza a favor y paliza en contra.

Escribe un HTML en analisis/graficas/ y, si hay Node con Playwright, también un PNG.
Ejemplo: python3 scripts/grafica.py wembanyama --mercado puntos --linea 24.5
"""
import argparse
import statistics
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from html import escape
from pathlib import Path

from lineas import MERCADOS, MONTERREY, SITIO, bajar_json, juegos, normal

CARPETA = Path(__file__).resolve().parent.parent / "analisis" / "graficas"
MESES = "ene feb mar abr may jun jul ago sep oct nov dic".split()
FONDO, TINTA, GRIS, REJILLA = "#191919", "#efefef", "#9c9c9c", "#303030"
CUMPLE, FALLA = "#0aac23", "#dc3c3d"
ANCHO, ALTO, BASE, TOPE = 680, 300, 200, 34  # lienzo de cada panel, en px
CAPTURA = """
const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 760, height: 800 }, deviceScaleFactor: 2 });
  await p.goto('file://' + process.argv[1]);
  await p.screenshot({ path: process.argv[2], fullPage: true });
  await b.close();
})().catch((e) => { console.error(e.message); process.exit(1); });
"""


def buscar(texto):
    with ThreadPoolExecutor(8) as hilos:
        equipos = bajar_json(f"{SITIO}/teams?limit=40")["sports"][0]["leagues"][0]["teams"]
        planteles = hilos.map(
            lambda e: bajar_json(f"{SITIO}/teams/{e['team']['id']}/roster"), equipos)
        hallados = [(a["id"], a["displayName"], p["team"]["abbreviation"])
                    for p in planteles for a in p["athletes"]
                    if normal(texto) in normal(a["displayName"])]
    if len(hallados) != 1:
        nombres = ", ".join(f"{n} ({e})" for _, n, e in hallados) or "ninguno"
        sys.exit(f"Error: se necesita un solo jugador; hallados: {nombres}.")
    return hallados[0]


def panel(titulo, detalle, todos, barras, valor, linea, lado, maximo, vacio):
    """todos: juegos del más reciente al más antiguo. Se cuentan todos, aunque no quepan."""
    def pasa(j):
        return valor(j) > linea if lado == "más" else valor(j) < linea
    lista = todos[:barras][::-1]
    cumple = [pasa(j) for j in lista]
    if not todos:
        return (f"<section><h2>{escape(titulo)}</h2><p>{escape(detalle)}</p>"
                f"<p class='vacio'>{escape(vacio)}</p></section>")
    def y(v):
        return BASE - v / maximo * (BASE - TOPE)
    paso = (ANCHO - 84) / len(lista)
    partes = [f"<line x1='0' x2='{ANCHO}' y1='{BASE}' y2='{BASE}' stroke='{REJILLA}'/>"]
    textos = []  # van al final para que la línea punteada no los cruce
    for i, (j, ok) in enumerate(zip(lista, cumple)):
        x, v = paso * (i + 0.5), valor(j)
        alto, ancho = BASE - y(v), 24
        radio = min(4, alto)
        if v:
            partes.append(
                f"<path d='M{x - ancho / 2:.1f},{BASE} v{-(alto - radio):.1f} "
                f"q0,{-radio} {radio},{-radio} h{ancho - 2 * radio} q{radio},0 {radio},{radio} "
                f"v{alto - radio:.1f} z' fill='{CUMPLE if ok else FALLA}'/>")
        mes, dia = j["fecha"].split("/")
        rival = j["rival"].replace("vs ", "")
        textos.append(
            f"<text class='v' x='{x:.1f}' y='{y(v) - 8:.1f}'>{v}</text>"
            f"<text class='m' x='{x:.1f}' y='{BASE + 19}'>{'✓' if ok else '✗'}</text>"
            f"<text class='r' x='{x:.1f}' y='{BASE + 38}'>{escape(rival)}</text>"
            f"<text x='{x:.1f}' y='{BASE + 55}'>{dia} {MESES[int(mes) - 1]}</text>"
            f"<text x='{x:.1f}' y='{BASE + 72}'>{j['min']} min</text>"
            f"<text x='{x:.1f}' y='{BASE + 89}'>{j['margen']:+d}</text>")
    partes.append(f"<line x1='0' x2='{ANCHO - 84}' y1='{y(linea):.1f}' y2='{y(linea):.1f}' "
                  f"stroke='{GRIS}' stroke-width='1.5' stroke-dasharray='6 4'/>"
                  f"<text class='l' x='{ANCHO - 76}' y='{y(linea) + 4:.1f}'>línea {linea:g}</text>")
    partes += textos
    aciertos = sum(map(pasa, todos))
    media = statistics.mean(valor(j) for j in todos)
    minutos = statistics.mean(j["min"] for j in todos)
    if len(todos) > barras:
        detalle += f" · se ven los {barras} más recientes"
    return (f"<section><div class='fila'><h2>{escape(titulo)}</h2>"
            f"<strong>{aciertos} de {len(todos)}</strong></div>"
            f"<p>{escape(detalle)} · promedio {media:.1f} · {minutos:.0f} min</p>"
            f"<svg viewBox='0 0 {ANCHO} {ALTO}' role='img' "
            f"aria-label='{escape(titulo)}: {aciertos} de {len(todos)}'>"
            f"{''.join(partes)}</svg></section>")


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("jugador")
    p.add_argument("--mercado", default="puntos", choices=[m[0] for m in MERCADOS.values()])
    p.add_argument("--linea", required=True, type=float)
    p.add_argument("--lado", default="más", choices=["más", "menos"])
    p.add_argument("--paliza", type=int, default=13, help="diferencia mínima de puntos")
    p.add_argument("--juegos", type=int, default=10, help="máximo de barras por panel")
    args = p.parse_args()

    atleta, nombre, equipo = buscar(args.jugador)
    todos = juegos(atleta)
    if not todos:
        sys.exit(f"Error: no hay juegos de temporada regular de {nombre}.")
    estadisticas = next(m[1] for m in MERCADOS.values() if m[0] == args.mercado)

    def valor(juego):
        return sum(juego[e] for e in estadisticas)

    grupos = [
        (f"Normal: últimos {min(args.juegos, len(todos))} juegos", "Con cualquier marcador",
         todos[:args.juegos], ""),
        ("Paliza a favor", f"Su equipo ganó por {args.paliza} o más",
         [j for j in todos if j["margen"] >= args.paliza],
         f"No ha ganado por {args.paliza} o más con él en la cancha."),
        ("Paliza en contra", f"Su equipo perdió por {args.paliza} o más",
         [j for j in todos if j["margen"] <= -args.paliza],
         f"No ha perdido por {args.paliza} o más esta temporada en los juegos que jugó."),
    ]
    # Misma escala en los tres paneles para poder compararlos a simple vista.
    maximo = max([args.linea] + [valor(j) for g in grupos for j in g[2][:args.juegos]])
    paneles = []
    for titulo, detalle, lista, vacio in grupos:
        paneles.append(panel(titulo, detalle, lista, args.juegos, valor, args.linea, args.lado,
                             maximo, vacio))
    aciertos = sum(valor(j) > args.linea if args.lado == "más" else valor(j) < args.linea
                   for j in todos)
    hoy = datetime.now(MONTERREY)
    pagina = f"""<!DOCTYPE html>
<html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{escape(nombre)}: {args.lado} de {args.linea:g} {args.mercado}</title>
<style>
body {{ margin:0 auto; max-width:680px; padding:32px 40px; background:{FONDO}; color:{TINTA};
  font-family:system-ui,-apple-system,"Segoe UI","DejaVu Sans",sans-serif; }}
h1 {{ font-size:30px; margin:0 0 4px; }} h2 {{ font-size:21px; margin:0; }}
p {{ color:{GRIS}; font-size:16px; margin:4px 0 0; }}
section {{ border-top:1px solid {REJILLA}; margin-top:24px; padding-top:20px; }}
.fila {{ display:flex; justify-content:space-between; align-items:baseline; }}
.fila strong {{ font-size:24px; }} .vacio {{ padding:20px 0; color:{TINTA}; }}
svg {{ display:block; width:100%; margin-top:8px; }}
text {{ fill:{GRIS}; font-size:13px; text-anchor:middle; }}
text.v {{ fill:{TINTA}; font-size:17px; font-weight:600; paint-order:stroke; stroke:{FONDO};
  stroke-width:5px; }}
text.m,text.r {{ fill:{TINTA}; font-size:14px; }} text.l {{ text-anchor:start; }}
</style>
<h1>{escape(nombre)} ({equipo})</h1>
<p>{args.lado.capitalize()} de {args.linea:g} {args.mercado} · temporada {aciertos} de {len(todos)}
 ({aciertos / len(todos):.0%})</p>
{''.join(paneles)}
<section><p>✓ cumplió la línea, ✗ falló. Debajo: rival (@ = de visita), fecha, minutos y diferencia
 final. Solo juegos en los que participó. Fuente: ESPN, {hoy:%Y-%m-%d %H:%M} de Monterrey.</p></section>
</html>
"""
    CARPETA.mkdir(parents=True, exist_ok=True)
    base = f"{hoy:%Y-%m-%d}_{normal(nombre).replace(' ', '-')}_{args.mercado}_{args.linea:g}"
    ruta = CARPETA / f"{base}.html"
    ruta.write_text(pagina, encoding="utf-8")
    print(ruta)
    imagen = ruta.with_suffix(".png")
    try:
        subprocess.run(["node", "-e", CAPTURA, str(ruta), str(imagen)], check=True, timeout=60)
        print(imagen)
    except (OSError, subprocess.SubprocessError) as error:
        print(f"Aviso: no se creó el PNG ({error}).", file=sys.stderr)


if __name__ == "__main__":
    main()
