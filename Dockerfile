FROM python:3.12-slim

# bubblewrap : un Linux séparé par agent, sur Ubuntu et le Spark.
RUN apt-get update && apt-get install -y --no-install-recommends bubblewrap && rm -rf /var/lib/apt/lists/*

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
