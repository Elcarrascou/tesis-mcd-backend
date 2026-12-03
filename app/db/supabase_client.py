"""Cliente Supabase server-side.

Usa la clave service_role: salta RLS y permite ESCRIBIR en las tablas
operacionales (ml_predictions, ai_decisions…). Esa clave es secreta y vive solo
en el entorno del backend (config.py) — nunca en el navegador ni en git.

El free tier de Supabase es suficiente para todo el desarrollo.
"""

from __future__ import annotations

from functools import lru_cache

from supabase import Client, create_client

from app.config import get_settings


@lru_cache
def get_client() -> Client:
    s = get_settings()
    if not s.supabase_url or not s.supabase_service_role_key:
        raise RuntimeError(
            "Faltan SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY en el entorno (.env)"
        )
    return create_client(s.supabase_url, s.supabase_service_role_key)


def insert_predictions(rows: list[dict]) -> None:
    """Inserta filas en ml_predictions."""
    if not rows:
        return
    get_client().table("ml_predictions").insert(rows).execute()


def insert_decisions(rows: list[dict]) -> None:
    """Inserta filas en ai_decisions."""
    if not rows:
        return
    get_client().table("ai_decisions").insert(rows).execute()


def insert_metrics(rows: list[dict]) -> None:
    """Inserta filas de evaluación/backtest en model_metrics."""
    if not rows:
        return
    get_client().table("model_metrics").insert(rows).execute()


def count_since(table: str, column: str, since_iso: str) -> int:
    """Cuántas filas de `table` tienen `column >= since_iso` (guard de corrida diaria)."""
    r = (
        get_client()
        .table(table)
        .select("id", count="exact")
        .gte(column, since_iso)
        .limit(1)
        .execute()
    )
    return r.count or 0


def get_portfolio() -> list[dict]:
    """Lee las posiciones del portafolio (cantidad y costo promedio)."""
    res = (
        get_client()
        .table("portfolio")
        .select("symbol,quantity,avg_price")
        .execute()
    )
    return res.data or []


def upsert_portfolio(rows: list[dict]) -> None:
    """Actualiza la valuación de las posiciones (upsert por symbol único)."""
    if not rows:
        return
    get_client().table("portfolio").upsert(rows, on_conflict="symbol").execute()


def delete_position(symbol: str) -> None:
    """Elimina una posición cerrada (cantidad 0) del portafolio."""
    get_client().table("portfolio").delete().eq("symbol", symbol).execute()


def get_movements() -> list[dict]:
    """Libro de movimientos (seed + fills del broker), en orden cronológico."""
    res = (
        get_client()
        .table("movements")
        .select("symbol,side,quantity,price,amount,alpaca_order_id,executed_at")
        .order("executed_at")
        .execute()
    )
    return res.data or []


def insert_movements(rows: list[dict]) -> None:
    """Agrega fills del broker a movements (Fase I)."""
    if not rows:
        return
    get_client().table("movements").insert(rows).execute()


def replace_movements(rows: list[dict]) -> None:
    """Reemplaza TODOS los movimientos (re-seed coherente, ver app/pipeline/reseed.py)."""
    if not rows:
        return
    client = get_client()
    client.table("movements").delete().gte("id", 0).execute()
    client.table("movements").insert(rows).execute()


def replace_performance(rows: list[dict]) -> None:
    """Reemplaza TODA la serie de performance (backfill con precios reales)."""
    if not rows:
        return
    client = get_client()
    client.table("performance").delete().gte("id", 0).execute()
    client.table("performance").insert(rows).execute()


def get_recent_decisions(limit: int = 60, symbol: str | None = None) -> list[dict]:
    """Últimas decisiones del agente (más recientes primero)."""
    q = (
        get_client()
        .table("ai_decisions")
        .select("symbol,action,confidence,rationale,engine,created_at")
    )
    if symbol:
        q = q.eq("symbol", symbol)
    res = q.order("created_at", desc=True).limit(limit).execute()
    return res.data or []


def get_recent_predictions(symbol: str, limit: int = 12) -> list[dict]:
    """Últimas predicciones ML de un símbolo (más recientes primero)."""
    res = (
        get_client()
        .table("ml_predictions")
        .select("model,prediction_type,predicted_value,signal,confidence,horizon_days,predicted_at")
        .eq("symbol", symbol)
        .order("predicted_at", desc=True)
        .limit(limit)
        .execute()
    )
    return res.data or []


def get_performance_tail(n: int = 10) -> list[dict]:
    """Últimas `n` filas de performance (más recientes primero)."""
    res = (
        get_client()
        .table("performance")
        .select(
            "snapshot_date,total_value,daily_return_pct,"
            "cumulative_return_pct,benchmark_return_pct"
        )
        .order("snapshot_date", desc=True)
        .limit(n)
        .execute()
    )
    return res.data or []


def get_last_performance(before: str | None = None) -> dict | None:
    """Última fila de performance (para el retorno diario encadenado).

    Con `before` (YYYY-MM-DD) devuelve la última fila ANTERIOR a esa fecha, para
    que re-escribir la fila de un día no calcule el retorno contra sí misma.
    """
    q = get_client().table("performance").select("snapshot_date,total_value")
    if before:
        q = q.lt("snapshot_date", before)
    res = q.order("snapshot_date", desc=True).limit(1).execute()
    return res.data[0] if res.data else None


def upsert_performance(row: dict) -> None:
    """Inserta/actualiza la fila diaria de performance (upsert por snapshot_date)."""
    get_client().table("performance").upsert(row, on_conflict="snapshot_date").execute()
