# Base image pinned by version AND digest; Dependabot proposes digest bumps.
ARG PYTHON=python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

# ---- deps: hash-checked install, then download the embedding model once ----
FROM ${PYTHON} AS deps
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
COPY requirements.txt /tmp/requirements.txt
RUN /opt/venv/bin/pip install --require-hashes -r /tmp/requirements.txt
# Baked into the image: the container starts without network access to a
# model hub, and every replica runs exactly the same model.
RUN /opt/venv/bin/python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/opt/models')" \
 && chmod -R a+rX /opt/models

# ---- runtime: venv + model + source, as an unprivileged user ----
FROM ${PYTHON}
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    PATH=/opt/venv/bin:$PATH PYTHONPATH=/srv/src \
    DOCUMIND_EMBEDDING_CACHE_DIR=/opt/models HF_HUB_OFFLINE=1
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin app
COPY --from=deps /opt/venv /opt/venv
COPY --from=deps /opt/models /opt/models
WORKDIR /srv
COPY alembic.ini ./
COPY migrations ./migrations
COPY src ./src
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"]
CMD ["uvicorn", "--factory", "documind.api:app", "--host", "0.0.0.0", "--port", "8000"]
