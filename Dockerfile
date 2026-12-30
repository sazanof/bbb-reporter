FROM python:3.12-slim

ARG INSTALL_ASR=1
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /opt/bbb-reporter

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt requirements-asr.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && if [ "$INSTALL_ASR" = "1" ]; then pip install --no-cache-dir -r requirements-asr.txt; fi

COPY . .
RUN python scripts/compile_messages.py \
    && useradd --create-home --shell /usr/sbin/nologin bbb-reporter \
    && mkdir -p /data \
    && chown -R bbb-reporter:bbb-reporter /data /opt/bbb-reporter

USER bbb-reporter
ENV DATA_DIR=/data \
    DATABASE_URL=sqlite:////data/bbb-reporter.db

EXPOSE 8001
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8001"]
