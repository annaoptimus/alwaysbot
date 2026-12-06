FROM python:3.12-slim

WORKDIR /app
COPY src /app/src
COPY configs /app/configs

ENV PYTHONPATH=/app/src
ENV PYTHONUNBUFFERED=1
ENV ALWAYSBOT_HOME=/data
ENV ALWAYSBOT_CONFIG=/app/configs/bot.example.json

VOLUME /data
EXPOSE 8787

CMD ["python", "-m", "alwaysbot", "serve", "--host", "0.0.0.0", "--port", "8787"]
