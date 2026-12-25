# One image for the API, the worker and the scheduler. Without a command it runs all of them.
FROM python:3.12-slim AS build
WORKDIR /src
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
COPY backend/requirements.lock ./
RUN pip install --require-hashes -r requirements.lock
COPY simulator ./simulator
COPY backend ./backend
RUN pip install --no-deps ./simulator ./backend \
  && find /opt/venv -name tests -type d -prune -exec rm -rf {} + \
  && python -m compileall -q /opt/venv/lib

FROM python:3.12-slim
# The memory of the hosted plan is small, so one thread and few allocator arenas per process.
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
  OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MALLOC_ARENA_MAX=2 PORT=8083
RUN useradd --system --uid 10001 --home-dir /srv guardian
WORKDIR /srv
COPY --from=build /opt/venv /opt/venv
COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
COPY --chmod=755 backend/docker/start.sh ./start.sh
USER guardian
EXPOSE 8083
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s CMD \
  ["python", "-c", "import os, urllib.request as r; r.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/health', timeout=4)"]
CMD ["./start.sh"]
