FROM python:3.14-slim

# Production settings are the default: the image refuses to boot without a
# DJANGO_SECRET_KEY and starts with DEBUG=False. Local development passes
# DJANGO_SETTINGS_MODULE=config.settings.dev explicitly.
# FastEmbed's own default is /tmp, where a new container would download the model again.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_SETTINGS_MODULE=config.settings.prod \
    FASTEMBED_CACHE_PATH=/home/appuser/.cache/fastembed

WORKDIR /app

COPY requirements.lock .
RUN python -m pip install --no-cache-dir --require-hashes -r requirements.lock \
    && python -m pip check

COPY . .

RUN adduser --disabled-password --gecos "" appuser \
    && mkdir -p /home/appuser/.cache/fastembed /app/staticfiles /app/media \
    && chown -R appuser:appuser /home/appuser/.cache \
    && chown -R appuser /app
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/', timeout=4).status == 200 else 1)"

# A chat stream keeps its thread until the answer ends. One thread per process
# would let a few streams block every other request.
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2", "--threads", "8", "--timeout", "60"]
