"""CLI entry: `uv run triage-ai` or `python -m triage_ai.main`."""

import uvicorn

from triage_ai.config import get_settings


def run() -> None:
    settings = get_settings()
    uvicorn.run(
        "triage_ai.main:app",
        host="0.0.0.0",
        port=8000,
        reload=not settings.is_prod,
    )


if __name__ == "__main__":
    run()
