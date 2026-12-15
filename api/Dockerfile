FROM python:3.12-slim AS build

WORKDIR /build
COPY pyproject.toml ./
COPY app/ app/
RUN python -m venv /opt/venv \
    && /opt/venv/bin/python -m pip install --no-cache-dir .

FROM python:3.12-slim

ENV HOME=/home/pulseguard \
    PATH="/opt/venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN useradd --create-home --user-group --uid 1000 pulseguard
WORKDIR /home/pulseguard/app
COPY --from=build /opt/venv /opt/venv
COPY --chown=pulseguard:pulseguard alembic.ini ./
COPY --chown=pulseguard:pulseguard alembic/ alembic/

USER pulseguard
EXPOSE 8000 7860

CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port \"${PORT:-8000}\""]
