FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

# install build-essential (for triton/torch compiler), git, git-lfs, chromium and tzdata
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y \
    build-essential \
    git \
    git-lfs \
    chromium \
    tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && chmod +x /usr/bin/chromium \
    && git config --global --add safe.directory '*' \
    && git lfs install

# for kaleido and torch/triton C compiler
ENV BROWSER_PATH=/usr/bin/chromium 
ENV CC=gcc
ENV TZ=Europe/Copenhagen

WORKDIR /app

COPY dynaword /app/dynaword

COPY annotator-bot/requirements.txt /app/annotator-bot/

WORKDIR /app/annotator-bot
RUN uv pip install --system --no-cache -r requirements.txt

COPY repos /app/repos
COPY annotator-bot /app/annotator-bot
COPY config.yaml /app/config.yaml

EXPOSE 8080

CMD ["uvicorn", "src.app:app", "--host", "0.0.0.0", "--port", "8080"]