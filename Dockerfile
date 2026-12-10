FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"
WORKDIR /app
RUN python -m pip install --no-cache-dir 'uv>=0.9,<1.0'
COPY pyproject.toml ./
RUN uv sync --no-dev
COPY lifesync_ops ./lifesync_ops
COPY static ./static
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn lifesync_ops.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
