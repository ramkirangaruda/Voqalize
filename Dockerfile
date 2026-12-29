# The Highway Saathi server for any container host (render.yaml uses Render's native
# Python runtime instead, which builds faster). Build and run:
#   docker build -t saathi .
#   docker run -p 8000:8000 --env-file .env saathi
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8000

WORKDIR /app
COPY backend/requirements.lock backend/requirements.lock
RUN pip install --require-hashes -r backend/requirements.lock

COPY backend backend
COPY frontend frontend
COPY tools tools

# Real roads from the "road-data" release (skipped if a roads.json.gz was copied in;
# the server falls back to the demo roads if the download fails). --build-arg ROADS_URL=off to skip.
ARG ROADS_URL=
RUN ROADS_URL="$ROADS_URL" python tools/get_roads.py
# Face models for the driver photo checks (never fails the build).
RUN python tools/get_face_models.py

RUN useradd --create-home --uid 10001 saathi && chown -R saathi /app/backend/data
USER saathi
WORKDIR /app/backend
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=15s --start-period=180s \
  CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/healthz', timeout=4)"
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips '*'"]
