FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 REPOLENS_DATA=/tmp/repolens
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --system --uid 10001 repolens
COPY *.py *.js *.css index.html ./
COPY migrations ./migrations
COPY assets ./assets
USER 10001
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "8", "--timeout", "150", "wsgi:create_app()"]
