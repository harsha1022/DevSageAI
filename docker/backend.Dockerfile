FROM python:3.12-slim AS builder

WORKDIR /build

RUN pip install --no-cache-dir uv

COPY backend/pyproject.toml backend/uv.lock ./
COPY backend/app ./app

RUN uv venv /opt/venv \
    && uv export --frozen --no-dev --no-emit-project -o /tmp/requirements.txt \
    && UV_PROJECT_ENVIRONMENT=/opt/venv uv pip install --python /opt/venv/bin/python --no-cache -r /tmp/requirements.txt \
    && UV_PROJECT_ENVIRONMENT=/opt/venv uv pip install --python /opt/venv/bin/python --no-cache --no-deps . \
    && rm -f /tmp/requirements.txt

FROM python:3.12-slim AS runtime

WORKDIR /app

RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin devsage

COPY --from=builder /opt/venv /opt/venv
COPY backend/app /app/app

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE="1" \
    PYTHONUNBUFFERED="1"

RUN chown -R 10001:10001 /app

USER 10001:10001

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
