# syntax=docker/dockerfile:1
# DustTrack backend API — multi-stage build.
#   docker build -t dusttrack-backend .               -> runtime image
#   docker build --target test -t dusttrack-backend-test .  -> runs the test suite

ARG PYTHON_IMAGE=python:3.13-slim

# ---- builder: install pinned dependencies into an isolated virtualenv ----
FROM ${PYTHON_IMAGE} AS builder
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
COPY requirements.txt .
RUN pip install --no-deps -r requirements.txt && pip check

# ---- test: runtime deps + pytest; build fails if tests fail ----
FROM builder AS test
COPY requirements-dev.txt .
RUN pip install -r requirements-dev.txt
WORKDIR /app
COPY pytest.ini .
COPY dusttrack_backend ./dusttrack_backend
COPY tests ./tests
RUN python -m pytest -p no:cacheprovider

# ---- runtime: slim, non-root ----
FROM ${PYTHON_IMAGE} AS runtime
# Debian security updates released after the base image was built, and no pip in the
# runtime image (its vendored urllib3/msgpack are flagged by Trivy and pip is not needed).
RUN apt-get update && apt-get upgrade -y --no-install-recommends \
 && rm -rf /var/lib/apt/lists/* \
 && python -m pip uninstall -y pip setuptools wheel
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    DATABASE_PATH=/data/db/dusttrack.db \
    UPLOAD_DIR=/data/uploads
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app \
 && mkdir -p /data/db /data/uploads \
 && chown -R app:app /data
COPY --from=builder /opt/venv /opt/venv
RUN /opt/venv/bin/python -m pip uninstall -y pip setuptools wheel
WORKDIR /app
COPY --chown=root:root dusttrack_backend ./dusttrack_backend
USER 10001:10001
EXPOSE 8000
VOLUME ["/data"]
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"
# exec form: uvicorn is PID 1 and receives SIGTERM for graceful shutdown.
CMD ["uvicorn", "--factory", "dusttrack_backend.main:create_app", "--host", "0.0.0.0", "--port", "8000", \
     "--timeout-graceful-shutdown", "20", "--no-server-header"]
