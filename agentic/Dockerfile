# The assistant (agentic/). Build context: the repository root, because it runs on the engine in backend/.
#   docker build -f agentic/Dockerfile -t cytonn-weekly-agentic .
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    CYTONN_DATA_DIR=/app/data \
    CYTONN_MAIN_DATA=/app/data

WORKDIR /app/backend

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 fonts-crosextra-carlito \
    && rm -rf /var/lib/apt/lists/*

COPY backend/pyproject.toml ./
RUN mkdir -p src/cytonn_weekly \
    && touch src/cytonn_weekly/__init__.py \
    && pip install --no-cache-dir -e .

COPY backend/src ./src
COPY backend/api ./api
COPY agentic /app/agentic

RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin cytonn \
    && mkdir -p /app/data \
    && chown cytonn:cytonn /app/data
USER cytonn

WORKDIR /app/agentic
EXPOSE 8010

HEALTHCHECK --interval=15s --timeout=5s --retries=5 --start-period=30s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8010/api/session', timeout=4)"]

CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8010"]
