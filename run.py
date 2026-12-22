"""Entrypoint to launch Pizza Browser locally."""

import uvicorn

from app.config import AppSettings

if __name__ == "__main__":
    settings = AppSettings.from_env()
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )
