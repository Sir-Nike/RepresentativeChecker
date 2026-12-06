FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATABASE_PATH=/app/data/rep_checker.db \
    UPLOAD_DIR=/app/data/uploads \
    HOST=0.0.0.0 \
    PORT=8000

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --no-cache-dir . && mkdir -p /app/data/uploads

EXPOSE 8000

CMD ["uvicorn", "rep_checker.app:app", "--host", "0.0.0.0", "--port", "8000"]
