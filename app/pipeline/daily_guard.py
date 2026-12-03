"""Guard de corrida diaria: evita escribir dos veces el mismo día.

GitHub Actions no garantiza la hora de los `schedule` (en septiembre partían 4-7 h
tarde) y a veces hay que correr el pipeline a mano. Si después llega la corrida
programada, predict/decide volverían a insertar filas del mismo día. Este guard
consulta si ya hay filas desde las 00:00 UTC de hoy y, si las hay, el pipeline se
salta la escritura (y las órdenes). `--force` lo desactiva.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime

from app.db.supabase_client import count_since


def day_start_utc(day: date | None = None) -> str:
    """ISO de las 00:00 UTC del día (hoy en UTC por defecto)."""
    d = day or datetime.now(UTC).date()
    return f"{d.isoformat()}T00:00:00+00:00"


def already_ran_today(
    table: str,
    column: str,
    *,
    day: date | None = None,
    counter: Callable[[str, str, str], int] = count_since,
) -> int:
    """Filas ya escritas hoy en `table` (0 = no ha corrido hoy)."""
    return counter(table, column, day_start_utc(day))
