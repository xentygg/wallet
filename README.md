# betlab — laboratorio de apuestas con "comité de analistas"

Idea: varios analistas (modelos y, más adelante, agentes de Claude) analizan cada partido
y **solo se apuesta cuando el comité coincide en que hay valor**. Antes de poner un peso,
todo se valida con un **backtest honesto** sobre datos históricos.

> ⚠️ Proyecto educativo. Ganarle al mercado de apuestas es muy difícil y la mayoría de
> sistemas pierden. No apuestes dinero que no puedas perder.

## Fase 1: backtest

- **Datos**: resultados y cuotas 1X2 (apertura y cierre) de [football-data.co.uk](https://www.football-data.co.uk)
  para las principales ligas europeas. Se descargan y guardan en `data/raw/`.
- **Analistas**:
  - `dixon_coles`: modelo de goles Poisson (ataque/defensa por equipo, ventaja de local,
    corrección de marcadores bajos, ponderación temporal).
  - `elo`: ratings Elo por resultado + logit ordenado para obtener probabilidades 1X2.
- **Comité**: `all` (todos ven valor), `avg` (el promedio ve valor) o `any`.
- **Walk-forward**: cada semana los analistas se re-entrenan **solo con partidos anteriores**
  (hay un test que verifica que no se use información del futuro).
- **Métricas**: ROI, aciertos, drawdown, p-valor, y lo más importante:
  - **CLV** (Closing Line Value): si tu cuota fue mejor que la probabilidad justa del
    cierre de Pinnacle. Es la mejor señal de ventaja real.
  - **Log-loss modelo vs. mercado**: si el modelo predice peor que el mercado, no hay ventaja.

### Uso

```bash
pip install -r requirements.txt

# Premier League, entrenando desde 2019/20 y apostando desde 2021/22 a cuota de Pinnacle
python -m betlab backtest --leagues E0 --from-season 2019 --to-season 2023

# Varias ligas, apostando a la mejor cuota del mercado, sin empates, con Kelly fraccional
python -m betlab backtest --leagues E0 SP1 I1 D1 --price max --sides HA --staking kelly

# Comité más permisivo
python -m betlab backtest --leagues E0 --consensus avg --min-edge 0.03

python -m pytest -q   # tests
```

Ligas: `E0` Premier, `E1` Championship, `SP1` LaLiga, `I1` Serie A, `D1` Bundesliga,
`F1` Ligue 1, `N1` Eredivisie, `P1` Portugal.

Las apuestas quedan en `reports/apuestas.csv`.

### Primeros resultados (2021/22–2023/24)

| Prueba | Apuestas | ROI | CLV medio | Log-loss modelo / cierre |
|---|---|---|---|---|
| Premier, cuota Pinnacle | 448 | -6.3% | -3.8% | 0.955 / 0.932 |
| 4 ligas, mejor cuota | 2005 | -6.0% | -1.4% | 0.983 / 0.964 |

**Conclusión honesta:** dos modelos estadísticos simples **no le ganan al mercado**. Que
coincidan no basta si ambos saben menos que las casas. Este es el punto de partida que
hay que superar.

## Fase 2 (actual): agentes de Claude en modo papel

Los modelos proponen candidatos con valor; luego un comité de agentes de Claude los revisa:

| Agente | Enfoque |
|---|---|
| `noticias` | Lesiones, sanciones, alineaciones probables, rotaciones |
| `contexto` | Calendario, motivación, cambios de entrenador, derbis, viajes |
| `abogado` | Abogado del diablo: por qué el mercado podría tener razón |
| juez | Lee los informes y decide `apostar` o `pasar` con una probabilidad final |

Cada agente investiga con búsqueda web y entrega un veredicto con esquema JSON fijo. El
pick solo queda como `apuesta` si el juez aprueba **y** sigue habiendo valor
(probabilidad final × cuota − 1 ≥ umbral). Los descartados también se registran y se
liquidan de forma hipotética, para medir si los agentes realmente filtran bien.

> Los agentes **no se pueden validar con backtest**: Claude podría conocer resultados
> pasados y la web los revela. Solo se validan en papel, con picks registrados *antes*
> del partido (el historial de git sirve como sello de tiempo).

### Requisitos

Una API key de Anthropic en la variable de entorno `ANTHROPIC_API_KEY`. En local también
sirve `ant auth login`. Modelo: `claude-opus-5-5`, con respaldo automático del lado del
servidor si el modelo declina una solicitud.

### Uso

```bash
# Candidatos de los modelos para los próximos 7 días (sin agentes, gratis)
python -m betlab picks --leagues E0 SP1 I1 D1 F1

# Ver qué se enviaría a los agentes, sin llamar a la API
python -m betlab picks --agents --dry-run

# Revisión con agentes (máx. 5 candidatos por ejecución para controlar el gasto)
python -m betlab picks --agents --max-reviews 5 --price max

# Después de los partidos: resultado, cuota de cierre y CLV
python -m betlab settle
python -m betlab report
```

El registro queda en `ledger/picks.csv` y los informes completos de los agentes en
`ledger/informes/`. El reporte compara todos los candidatos de los modelos, los
aprobados por los agentes y los descartados.

Nota: el CLV se mide contra la probabilidad justa del cierre (sin margen). Apostar a la
cuota promedio (`avg`) ya parte con desventaja por el margen de las casas; `max` es más
realista si comparas casas antes de apostar.

## Próximas fases

1. Más analistas cuantitativos: xG, mercado de goles (over/under), movimiento de línea.
2. Ejecución programada cada semana (picks antes de la jornada, liquidación después).
3. Panel con historial, ROI y CLV.
