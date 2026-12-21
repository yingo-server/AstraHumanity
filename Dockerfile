# syntax=docker/dockerfile:1.7

# ---------- Stage 1: build the branded WebUI ----------
FROM node:22-bookworm-slim AS dashboard-builder

WORKDIR /src/dashboard

RUN corepack enable

COPY dashboard/package.json dashboard/pnpm-lock.yaml dashboard/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile

COPY pyproject.toml /tmp/pyproject.toml
COPY astrbot/core/utils/t2i/template/shiki_runtime.iife.js /src/astrbot/core/utils/t2i/template/shiki_runtime.iife.js
COPY dashboard/ ./

RUN pnpm run build \
    && mkdir -p dist/assets \
    && VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' /tmp/pyproject.toml | head -n 1)" \
    && test -n "$VERSION" \
    && printf '%s\n' "$VERSION" > dist/assets/version

# ---------- Stage 2: build Python environment with all dependencies ----------
FROM python:3.12-slim AS python-builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_INDEX_URL=https://pypi.org/simple

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        gcc build-essential python3-dev libffi-dev libssl-dev \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv

WORKDIR /src

COPY . /src
COPY --from=dashboard-builder /src/dashboard/dist /src/astrbot/dashboard/dist

# Build and install the project (wheel includes astrbot/dashboard/dist),
# plus the optional runtime helpers used by plugin/pip features.
RUN /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install . \
    && /opt/venv/bin/pip install socksio uv pilk "certifi>=2026.10.19" \
    && /opt/venv/bin/python -c "import astrbot, sqlalchemy, fastapi; print('python-deps-ok')" \
    && test -f /opt/venv/lib/python3.12/site-packages/astrbot/dashboard/dist/index.html

# ---------- Stage 3: slim runtime ----------
FROM python:3.12-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    ASTRBOT_ROOT=/AstraHumanity \
    DASHBOARD_PORT=6185 \
    ASTRBOT_PERSIST_PLUGIN_DEPS=1 \
    PATH="/opt/venv/bin:$PATH" \
    CHROME_BIN=/usr/bin/chromium \
    CHROMIUM_EXECUTABLE_PATH=/usr/bin/chromium \
    PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium \
    PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH=/usr/bin/chromium

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates bash ffmpeg fonts-noto-cjk fonts-dejavu-core \
        git ripgrep tini curl \
        chromium chromium-driver \
    && ln -sf /usr/bin/chromium /usr/local/bin/chromium-browser \
    && rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*.deb

WORKDIR /AstraHumanity

COPY --from=python-builder /opt/venv /opt/venv
COPY --from=python-builder /src /AstraHumanity

RUN mkdir -p /AstraHumanity/data /AstraHumanity/data/logs \
    && touch /AstraHumanity/.astrbot

# WebUI port inside the container (default 6185). Override with DASHBOARD_PORT, e.g. -e DASHBOARD_PORT=3005.
EXPOSE 6185

HEALTHCHECK --interval=30s --timeout=5s --start-period=45s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${DASHBOARD_PORT}/" >/dev/null || exit 1

ENTRYPOINT ["/usr/bin/tini", "-s", "--"]
CMD ["python", "main.py"]
