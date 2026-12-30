FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

WORKDIR /app

COPY pyproject.toml requirements.txt README.md ./
COPY travel_budget_agent ./travel_budget_agent
COPY deploy ./deploy
COPY server.py ./

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir ".[gcp]" \
    && useradd --create-home --shell /bin/bash agentuser \
    && mkdir -p /app/data \
    && chown -R agentuser:agentuser /app

USER agentuser

EXPOSE 8080

CMD ["uvicorn", "server:create_fastapi_app", "--factory", "--host", "0.0.0.0", "--port", "8080"]
