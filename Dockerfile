# SwitchBot Control: small Alpine image for amd64, arm64 and armv7 (Raspberry Pi, NanoPi).
# Bluetooth goes through the host's BlueZ: mount /run/dbus (see docker-compose.yml).
FROM python:3.13-alpine

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_ROOT_USER_ACTION=ignore \
    SKIP_CYTHON=1 \
    SBC_DATA=/data \
    SBC_PORT=8080

# tzdata: schedules follow TZ=Europe/Berlin etc. or a mounted /etc/localtime
RUN apk add --no-cache tzdata

WORKDIR /app
COPY requirements.txt .
# SKIP_CYTHON: where no wheel exists (armv7) use the pure Python D-Bus library
# instead of needing a compiler
RUN pip install -r requirements.txt
COPY switchbotcontrol ./switchbotcontrol
RUN python -m compileall -q switchbotcontrol

VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s \
    CMD wget -qO /dev/null "http://127.0.0.1:${SBC_PORT}/api/health" || exit 1
# Runs as root inside the container: BlueZ's D-Bus policy allows root
# (or the host's bluetooth group), and there is nothing else in here.
CMD ["python", "-m", "switchbotcontrol"]
