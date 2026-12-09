"""Guard de corrida diaria: evita escribir dos veces la misma sesión bursátil.

GitHub Actions no garantiza la hora de los `schedule` (se han visto retrasos de
3 a 13 h) y a veces hay que correr el pipeline a mano. Si después llega la
corrida programada, predict/decide volverían a insertar filas de la misma
sesión. Este guard consulta si ya hay filas desde las 00:00 de Nueva York del
día de sesión y, si las hay, el pipeline se salta la escritura (y las órdenes).
`--force` lo desactiva.

El día se cuenta en hora de Nueva York y no en UTC: una corrida retrasada que
termina pasada la medianoche UTC (p. ej. 00:39 UTC = 19:39 ET) sigue siendo de
la sesión de ese día y no debe consumir el turno de la sesión siguiente.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

from app.db.supabase_client import count_since

MARKET_TZ = ZoneInfo("America/New_York")


def session_day(now: datetime | None = None) -> date:
    """Día de sesión (fecha de Nueva York) al que pertenece la corrida."""
    return (now or datetime.now(UTC)).astimezone(MARKET_TZ).date()


def session_start_utc(day: date | None = None) -> str:
    """ISO UTC de las 00:00 de Nueva York del día de sesión (hoy por defecto)."""
    d = day or session_day()
    return datetime.combine(d, time.min, tzinfo=MARKET_TZ).astimezone(UTC).isoformat()


def already_ran_today(
    table: str,
    column: str,
    *,
    day: date | None = None,
    counter: Callable[[str, str, str], int] = count_since,
) -> int:
    """Filas ya escritas en `table` para la sesión de hoy (0 = no ha corrido)."""
    return counter(table, column, session_start_utc(day))
