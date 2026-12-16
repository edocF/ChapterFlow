FROM python:3.12-slim

RUN groupadd --gid 1000 agent \
    && useradd --uid 1000 --gid 1000 --create-home agent \
    && mkdir -p /workspace /skills /memory /opt/opensandbox \
    && chown agent:agent /workspace

ENV HOME=/home/agent PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /workspace
USER 1000:1000
CMD ["tail", "-f", "/dev/null"]
