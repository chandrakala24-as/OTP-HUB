# syntax=docker/dockerfile:1.7
# Demo ERP for testing the OTP hub's app-inbox channel. Built by docker-compose.yml (profile "demo"),
# which also passes the Python SDK (sdks/python) as the build context "sdk".
FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DEMO_ERP_DB=/data/demo-erp.db
RUN useradd --system --uid 10002 --user-group --home-dir /app --shell /usr/sbin/nologin erp \
    && mkdir /data && chown erp:erp /data
WORKDIR /app
COPY requirements.txt constraints.txt ./
RUN pip install -r requirements.txt -c constraints.txt
COPY --from=sdk src/mt_otp_hub ./mt_otp_hub
COPY app.py ./
COPY static ./static
USER erp
EXPOSE 8090
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/healthz', timeout=2)"
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8090"]
