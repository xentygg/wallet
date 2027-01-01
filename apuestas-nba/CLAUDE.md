# apuestas-nba

Registro y evaluación de picks de NBA. Responde en español y en corto.

## Contexto
- Casa: Playdoit. Horas en hora de Monterrey (UTC-6, sin horario de verano).
- Banca: $1,500 MXN. Máximo $50 MXN fijos por pick.
- Historial: ganancia previa de +$13,473.61 MXN, ya retirada. No mezclarla con estos picks ni con la banca.
  La bitácora del usuario (corte 1-ene-2027) dice +$13,973.61 al 30-dic-2026, $500 más. Deja pendiente un
  parlay perdido por Siakam sin monto confirmado; no asumas que explica la diferencia.
- Los montos de $500 y $1,000 por apuesta de esa bitácora son históricos; no aplican aquí.
- Sus estadísticas y lesiones pueden estar mal o viejas: verifica todo de nuevo.

## Antes de cada pick
- Verifica con fuentes del día: lesiones, minutos, rol, back-to-back y riesgo de paliza. Anota la fuente.
- Cuenta los últimos 5 y 10 juegos con la línea exacta.
- No inventes datos ni líneas. Lo que no se sepa se deja vacío y se dice.
- Las líneas de otras casas son solo referencia: confirma con el usuario la línea y el momio de Playdoit.
- Compara la probabilidad estimada con la que exige el momio. Si no hay ventaja clara, di "no apostar".
- Estima la probabilidad antes del partido y no la cambies después.

## Límites
- No borres picks perdidos ni edites picks cerrados.
- No sugieras subir la apuesta para recuperar pérdidas. Prefiere apuestas individuales.
- No entres a Playdoit, no apuestes por el usuario y no pidas contraseñas.
- No está demostrado que el método gane; no lo presentes como si lo estuviera.
- A los 100 picks cerrados, evalúalo. Si va perdiendo, recomienda parar o cambiarlo.

## Archivos
- `datos/picks.csv`: todos los picks. `apostado` es el monto en MXN (0 = sin dinero).
  `estado`: pendiente, ganado, perdido, push o anulado.
- `analisis/AAAA-MM-DD.md`: un análisis por día.
- `scripts/registro.py`: úsalo para modificar el CSV. Para pruebas, usa una copia con `--archivo`.

## Comandos
```
python3 scripts/registro.py pendientes
python3 scripts/registro.py momio -135
python3 scripts/registro.py agregar --help
python3 scripts/registro.py estimar 2 0.58            # una sola vez, antes del partido
python3 scripts/registro.py cerrar 1 --valor 3 --momio-cierre -110
python3 scripts/registro.py cerrar 1 --anulado        # el jugador no jugó
python3 scripts/registro.py resumen
```
El momio de cierre debe ser de la misma línea; si la línea cambió, déjalo vacío.
