FROM python:3.11-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

# Bots run one per process in parallel; keep numeric libraries single-threaded.
ENV OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MKL_NUM_THREADS=1 \
    NUMEXPR_NUM_THREADS=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
    ca-certificates git jq \
 && rm -rf /var/lib/apt/lists/*

# The engine is pure Python; numpy is installed for bots that want it.
RUN python -m pip install --upgrade pip \
 && python -m pip install numpy==2.1.3

WORKDIR /workspace

COPY codeclash/arenas/marketclash/runtime/ /workspace/

RUN find /workspace -name __pycache__ -prune -exec rm -rf {} + \
 && git init \
 && git config user.email "player@codeclash.com" \
 && git config user.name "Player" \
 && git add . \
 && git commit -m "Initial MarketClash workspace"

# Player setup runs `git fetch origin`; until the arena has its own GitHub repo, a local bare
# clone serves as origin (offline, no credentials needed).
RUN git clone --bare /workspace /opt/marketclash-origin.git \
 && git remote add origin /opt/marketclash-origin.git
