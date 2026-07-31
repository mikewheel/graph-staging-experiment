FROM python:3.14-slim

# git, so you can browse the fixture repo from inside the container too.
RUN apt-get update \
 && apt-get install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    IN_CONTAINER=1

WORKDIR /workspace

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

# The repo is bind-mounted over /workspace and owned by your host user;
# without this, git inside the container refuses to touch it.
RUN git config --global --add safe.directory '*'
