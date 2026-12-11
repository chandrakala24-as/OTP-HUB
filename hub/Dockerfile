# syntax=docker/dockerfile:1.7
# MT OTP Hub (Django 5 + DRF): one image for the web service (API + admin dashboard) and the
# Celery worker. Build it from the repository root, which holds both hub/ and dashboard/:
#
#   docker build -f hub/Dockerfile -t mt-otp-hub:2.0.0 .
#
# render.yaml and docker-compose.yml do this for you.
ARG PYTHON_VERSION=3.14
ARG NODE_VERSION=22

# 1. The admin dashboard (React + TypeScript) -> static files served by the hub (WhiteNoise).
FROM node:${NODE_VERSION}-slim AS dashboard
WORKDIR /dashboard
COPY dashboard/package.json dashboard/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY dashboard/ ./
RUN npm run build

# 2. Python wheels (with a compiler, in case a package has no prebuilt wheel for this Python).
FROM python:${PYTHON_VERSION}-slim AS wheels
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update && apt-get install -y --no-install-recommends build-essential && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY hub/requirements.txt hub/constraints.txt ./
RUN pip wheel --wheel-dir /wheels -r requirements.txt -c constraints.txt

# 3. The hub.
FROM python:${PYTHON_VERSION}-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DJANGO_SETTINGS_MODULE=otphub.settings \
    DASHBOARD_DIR=/app/dashboard_dist
RUN useradd --system --uid 10001 --user-group --home-dir /app --shell /usr/sbin/nologin hub
WORKDIR /app
COPY hub/requirements.txt hub/constraints.txt ./
RUN --mount=type=bind,from=wheels,source=/wheels,target=/wheels \
    pip install --no-index --find-links /wheels -r requirements.txt -c constraints.txt
COPY hub/manage.py ./
COPY hub/otphub ./otphub
COPY hub/hub ./hub
COPY --from=dashboard /dashboard/dist ./dashboard_dist
USER hub
EXPOSE 8000
# The web service: gunicorn on $PORT (Render sets it). The access log leaves out query strings,
# which can hold webhook tokens or user references. The worker runs this image with a Celery
# command instead (render.yaml, docker-compose.yml).
CMD ["sh", "-c", "exec gunicorn otphub.wsgi:application --bind 0.0.0.0:${PORT:-8000} --workers ${WEB_CONCURRENCY:-2} --threads ${GUNICORN_THREADS:-4} --timeout 60 --graceful-timeout 30 --access-logfile - --access-logformat '%(h)s \"%(m)s %(U)s\" %(s)s %(B)s %(M)sms'"]
