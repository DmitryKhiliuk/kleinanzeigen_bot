FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 --shell /usr/sbin/nologin bot

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY bot ./bot

RUN mkdir -p /app/data \
    && chown -R bot:bot /app

USER bot

CMD ["python", "-m", "bot"]
