FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TRADEFLOW_DATABASE_URL=sqlite:////data/tradeflow.db

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . && mkdir -p /data

EXPOSE 8000
CMD ["tradeflow", "serve", "--host", "0.0.0.0", "--port", "8000", "--seed"]
