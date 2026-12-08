# One image for the api, the worker and migrations; the ECS task chooses the command.
# CI builds it for linux/arm64 (Graviton).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/src

WORKDIR /app
RUN useradd --system --uid 10001 --home /app app

# Exactly the locked versions, each checked against its hash: nothing newer is picked up at build
# time. The app runs from src (PYTHONPATH), so nothing is built or downloaded beyond the lock.
COPY requirements.lock ./
RUN pip install --require-hashes --no-deps -r requirements.lock
COPY src ./src

COPY alembic.ini ./
COPY migrations ./migrations

USER app
EXPOSE 8000
# No HEALTHCHECK here: the worker and migrations use this image too and serve no HTTP. The api's
# check is set where the api runs (the ECS task definition and docker-compose.yml).
# --no-access-log: the api logs each request itself, without the query string (tokens, phone numbers).
CMD ["uvicorn", "mmpms.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "25", "--no-access-log"]
