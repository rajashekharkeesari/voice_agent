# The voice bot and the hospital tools server, in one container (for Render).
# The frontend is deployed separately (Vercel); see README.md "Deploying".
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first, so a code change does not reinstall them.
COPY backend/requirements.txt backend/requirements.txt
RUN pip install -r backend/requirements.txt

COPY backend backend
COPY start.sh start.sh

# Run as a normal user. It owns /app (including cache/data dirs), so volumes inherit app ownership.
RUN mkdir -p /app/backend/pipecat/cache /app/data \
    && useradd --create-home --uid 10001 app \
    && chmod +x start.sh \
    && chown -R app:app /app
USER app

# Render sets PORT; 7860 is the local default.
ENV PORT=7860
EXPOSE 7860

CMD ["./start.sh"]
