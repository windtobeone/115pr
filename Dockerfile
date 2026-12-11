FROM python:3.12-alpine

ENV PYTHONUNBUFFERED=1 \
    U115_IN_DOCKER=1 \
    U115_RELAY_HOST=0.0.0.0 \
    U115_RELAY_PORT=11580 \
    U115_DATA_DIR=/app/data \
    U115_EXEC_MODE=direct_115 \
    U115_ADMIN_AUTH=1

WORKDIR /app

COPY app/u115_relay_server.py app/dashboard_ui.py app/watch_tasks.py app/relay_config.json /app/
COPY app/ui /app/ui
COPY app/hig /app/hig

RUN mkdir -p /app/data

EXPOSE 11580

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:11580/health', timeout=3)" || exit 1

CMD ["python", "/app/u115_relay_server.py", "--pid", "/app/data/relay.pid"]
