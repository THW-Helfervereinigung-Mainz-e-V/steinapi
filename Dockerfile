# Basis-Image; beim Bau überschreibbar, z. B. mit Digest:
#   docker build --build-arg PYTHON_IMAGE=python:3.13-slim@sha256:<digest> -t steinapi .
ARG PYTHON_IMAGE=python:3.13-slim
FROM ${PYTHON_IMAGE}

# Zeitzone für Zeitstempel ohne Zonenangabe und für die Log-Ausgabe
ENV TZ=Europe/Berlin \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY divera.py steinapi.py ./

# Ohne root, feste UID/GID 65532; die config.json muss für diese UID lesbar sein.
# Eine andere UID (docker run --user, user: in Compose) geht ebenso, /app ist für alle lesbar.
RUN groupadd --system --gid 65532 steinapi \
 && useradd --system --uid 65532 --gid 65532 --no-create-home --shell /usr/sbin/nologin steinapi
USER 65532:65532

ENTRYPOINT ["python", "/app/divera.py"]
