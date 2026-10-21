FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
ENV CLOUDSHIELD_DATA_DIR=/data
RUN pip install --no-cache-dir httpx
COPY . /app/workload/

CMD ["sleep", "infinity"]
