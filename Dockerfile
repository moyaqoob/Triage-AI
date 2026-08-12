FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir uv

COPY pyproject.toml README.md ./
COPY triage_ai ./triage_ai

RUN uv pip install --system -e .

ENV APP_ENV=production
ENV CHECKPOINT_PATH=/data/checkpoints.db
ENV TICKET_STORE_PATH=/data/tickets.db
ENV REMEDIATION_DRY_RUN=true

VOLUME ["/data"]
EXPOSE 8000

CMD ["uvicorn", "triage_ai.main:app", "--host", "0.0.0.0", "--port", "8000"]
