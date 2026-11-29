FROM python:3.11-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
RUN apt-get update && apt-get install -y --no-install-recommends git jq ca-certificates && rm -rf /var/lib/apt/lists/*
RUN python -m pip install --no-cache-dir numpy==2.1.3
COPY worker.py sandbox.py /opt/marketclash/
COPY market_test.py /usr/local/bin/market-test
RUN chmod 755 /usr/local/bin/market-test
WORKDIR /workspace
RUN git init && git config user.email player@codeclash.com && git config user.name Player && git commit --allow-empty -m 'Public MarketClash workspace' && git clone --bare . /opt/marketclash-origin.git && git remote add origin /opt/marketclash-origin.git
