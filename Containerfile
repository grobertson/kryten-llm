FROM python:3.11-slim

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --create-home --uid 1001 kryten

COPY . /tmp/kryten-llm

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir /tmp/kryten-llm

RUN mkdir -p /etc/kryten/kryten-llm /var/lib/kryten/kryten-llm \
    && chown -R kryten:kryten /etc/kryten /var/lib/kryten

USER kryten

ENTRYPOINT ["python", "-m", "kryten_llm"]
CMD ["--config", "/etc/kryten/kryten-llm/config.json"]
