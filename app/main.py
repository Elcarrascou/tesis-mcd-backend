"""Punto de entrada de la API (FastAPI).

Levantar en desarrollo:
    uvicorn app.main:app --reload

Docs interactivas autogeneradas en http://localhost:8000/docs
"""

from __future__ import annotations

import logging
import re

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import agent, health, predict
from app.config import get_settings

settings = get_settings()


class RedactQueryToken(logging.Filter):
    """Oculta `?key=...` (token del agente) en el access log de uvicorn."""

    _pattern = re.compile(r"(?i)([?&]key=)[^&\s]+")

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                self._pattern.sub(r"\1***", a) if isinstance(a, str) else a
                for a in record.args
            )
        return True


logging.getLogger("uvicorn.access").addFilter(RedactQueryToken())

app = FastAPI(title=settings.app_name, version="0.1.0")

# Permite que la web (Vercel / localhost) llame a esta API desde el navegador.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(predict.router)
app.include_router(agent.router)
app.include_router(agent.files_router)


@app.get("/", tags=["infra"])
def root() -> dict:
    return {
        "service": settings.app_name,
        "docs": "/docs",
        "health": "/health",
    }
