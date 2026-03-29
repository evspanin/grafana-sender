FROM python:3.11-alpine

WORKDIR /app

RUN apk add --no-cache tzdata && \
    pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir --default-timeout=100 \
        requests \
        watchdog \
        croniter

COPY grafana_sender.py .

RUN touch report_bot.log && chmod 666 report_bot.log

RUN addgroup -S appgroup && \
    adduser -S appuser -G appgroup && \
    chown -R appuser:appgroup /app

USER appuser

ENV PYTHONUNBUFFERED=1 \
    CONFIG_DIR=/etc/config \
    TZ=Europe/Moscow

CMD ["python", "grafana_sender.py"]