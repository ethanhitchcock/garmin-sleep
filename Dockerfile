FROM python:3.13-slim

RUN pip install --no-cache-dir uv==0.11.32

WORKDIR /app
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 PYTHONUNBUFFERED=1 PATH=/app/.venv/bin:$PATH

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

RUN useradd --uid 10001 --no-create-home app && install -d -o app -g app -m 700 /data
USER app
ENV DATA_DIR=/data
VOLUME /data

ENTRYPOINT ["garmin-sleep"]
CMD ["watch"]
