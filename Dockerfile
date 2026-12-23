FROM python:3.13-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg git \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt requirements-ia.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Outils d'IA (SAM 2 + ProPainter). Pour une image plus légère sans eux :
#   docker compose build --build-arg IA=0
ARG IA=1
ARG SAM2_COMMIT=2b90b9f5ceec907a1c18123530e92e794ad901a4
ARG PROPAINTER_COMMIT=326782529a63d997cab80ab21439b92ed422b3d3
RUN if [ "$IA" = "1" ]; then \
      pip install --no-cache-dir -r requirements-ia.txt \
   && SAM2_BUILD_CUDA=0 pip install --no-cache-dir --no-build-isolation \
        "git+https://github.com/facebookresearch/sam2.git@${SAM2_COMMIT}" \
   && git clone https://github.com/sczhou/ProPainter /opt/ProPainter \
   && git -C /opt/ProPainter checkout "${PROPAINTER_COMMIT}" \
   && rm -rf /opt/ProPainter/.git /opt/ProPainter/web-demos /opt/ProPainter/inputs /opt/ProPainter/assets ; \
    fi

COPY app ./app

# Les vidéos, les comptes et les modèles d'IA téléchargés sont gardés dans /data.
ENV DATA_DIR=/data \
    U2NET_HOME=/data/modeles \
    PROPAINTER_DIR=/opt/ProPainter \
    PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8000

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
