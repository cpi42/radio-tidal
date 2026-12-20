FROM python:3.13-slim

ARG APP_VERSION=0.5.2
LABEL org.opencontainers.image.title="radio-tidal" \
      org.opencontainers.image.version="${APP_VERSION}"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data

WORKDIR /app

COPY app_config.py blacklist.py queue_controller.py radio_playlist.py ma_client.py radio_tidal_match.py tidal_matcher.py state_store.py runner.py playlist_exporter.py version.py ./

RUN mkdir -p /data

CMD ["python", "runner.py"]
