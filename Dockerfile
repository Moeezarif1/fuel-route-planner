FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_DEBUG=false \
    DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1 \
    SQLITE_PATH=/app/var/db.sqlite3 \
    CACHE_DIR=/app/var/cache

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
# The database is built into the image, so the container serves requests as soon as it starts.
RUN mkdir -p var \
    && DJANGO_SECRET_KEY=build-only python manage.py migrate --noinput \
    && DJANGO_SECRET_KEY=build-only python manage.py load_stations \
    && useradd --create-home app && chown -R app /app/var

USER app
EXPOSE 8000
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2", "--timeout", "120"]
