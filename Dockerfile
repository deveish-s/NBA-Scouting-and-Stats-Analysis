# syntax=docker/dockerfile:1
# NBA Scouting & Stats Agent: FastAPI service with the SQLite game logs and the
# Chroma index baked into the image, so a container starts ready to answer.
#
#   docker build -t nba-agent .
#   docker run -p 8000:8000 -e ANTHROPIC_API_KEY nba-agent
#
# Two stages: "builder" has pip and its caches; the final image only gets the
# finished virtualenv, which keeps it smaller and free of build leftovers.

ARG PYTHON_VERSION=3.13

# ---------- stage 1: install dependencies into a virtualenv ----------
FROM python:${PYTHON_VERSION}-slim AS builder
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
WORKDIR /build
# Copy only what pip needs first. Docker caches each step, so editing code later
# doesn't re-download every dependency; only a pyproject.toml change does.
COPY pyproject.toml README.md ./
COPY src ./src
# Install the dependencies, then remove the package itself: the code is copied
# to /app below and imported from there, so paths like data/ resolve under /app.
RUN pip install . && pip uninstall -y nba-agent

# ---------- stage 2: the runtime image ----------
FROM python:${PYTHON_VERSION}-slim
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/home/app \
    NBA_LLM=auto \
    LOG_LEVEL=info
# Run as a non-root user: if the process were ever compromised, it can't touch the system.
RUN useradd --create-home --uid 10001 app
COPY --from=builder /opt/venv /opt/venv
WORKDIR /app
COPY --chown=app:app config ./config
COPY --chown=app:app src ./src
COPY --chown=app:app eval ./eval
COPY --chown=app:app data/nba.sqlite ./data/nba.sqlite
COPY --chown=app:app data/reports ./data/reports
USER app
# Build the Chroma index at image build time. This also downloads the ONNX
# embedding model (~80 MB) into ~/.cache, so the container never downloads
# anything at startup and every container has the identical index.
RUN python -m nba_agent.rag.index

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"
# One uvicorn process; requests run in its thread pool (the endpoint is sync).
# Scale out with more containers rather than workers: each worker loads its own model copy.
CMD ["uvicorn", "nba_agent.api.app:app", "--host", "0.0.0.0", "--port", "8000", "--log-level", "info"]
