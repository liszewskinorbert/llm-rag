FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    RAG_DATA_DIR=/data
WORKDIR /app

ARG INSTALL_OCR=0
ARG INSTALL_RADEON=0
RUN --mount=type=secret,id=build_ca,target=/etc/ssl/certs/ca-certificates.crt \
    if [ "$INSTALL_OCR" = "1" ]; then \
      apt-get update && \
      apt-get install -y --no-install-recommends poppler-utils tesseract-ocr tesseract-ocr-pol fonts-dejavu-core && \
      rm -rf /var/lib/apt/lists/*; \
    fi
COPY requirements.txt requirements-container.txt requirements-radeon.txt ./
RUN --mount=type=secret,id=build_ca,target=/etc/ssl/certs/ca-certificates.crt \
    PIP_CERT=/etc/ssl/certs/ca-certificates.crt python -m pip install -r requirements-container.txt \
    && python -m pip check
RUN --mount=type=secret,id=build_ca,target=/etc/ssl/certs/ca-certificates.crt \
    if [ "$INSTALL_RADEON" = "1" ]; then \
      apt-get update && \
      apt-get install -y --no-install-recommends ocl-icd-libopencl1 mesa-opencl-icd && \
      rm -rf /var/lib/apt/lists/* && \
      PIP_CERT=/etc/ssl/certs/ca-certificates.crt python -m pip install --only-binary=:all: -r requirements-radeon.txt && \
      python -m pip check; \
    fi
RUN groupadd --system rag && useradd --system --gid rag --home-dir /data rag \
    && install -d -o rag -g rag -m 0700 /data

COPY --chown=rag:rag . .
RUN DJANGO_SECRET_KEY=build-only python manage.py collectstatic --noinput --verbosity 0

USER rag
EXPOSE 8000
ENTRYPOINT ["sh", "/app/docker-entrypoint.sh"]
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "4", "--timeout", "360"]
