FROM python:3.13-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# Les vidéos, les comptes et les modèles d'IA téléchargés sont gardés dans /data.
ENV DATA_DIR=/data \
    U2NET_HOME=/data/modeles \
    PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8000

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
