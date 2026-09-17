FROM python:3.12-slim

WORKDIR /srv/app

RUN pip install --no-cache-dir uv && useradd -r -u 10001 appuser
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY app ./app
COPY alembic ./alembic
COPY alembic.ini ./

ENV PATH="/srv/app/.venv/bin:$PATH"
USER appuser
EXPOSE 8000

CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
