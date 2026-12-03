"""Guard de corrida diaria (app/pipeline/daily_guard.py)."""

from datetime import date

from app.pipeline.daily_guard import already_ran_today, day_start_utc


def test_day_start_utc_formato():
    assert day_start_utc(date(2026, 12, 3)) == "2026-12-03T00:00:00+00:00"


def test_already_ran_today_consulta_desde_medianoche_utc():
    calls = []

    def counter(table, column, since):
        calls.append((table, column, since))
        return 24

    n = already_ran_today("ml_predictions", "predicted_at", day=date(2026, 12, 3), counter=counter)
    assert n == 24
    assert calls == [("ml_predictions", "predicted_at", "2026-12-03T00:00:00+00:00")]


def test_already_ran_today_cero_si_no_hay_filas():
    n = already_ran_today("ai_decisions", "created_at", day=date(2026, 12, 3), counter=lambda *a: 0)
    assert n == 0
