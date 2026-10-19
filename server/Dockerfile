FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends nginx \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
ENV PYTHONPATH=/app

COPY server/requirements.txt /app/server/requirements.txt
RUN pip install --no-cache-dir -r /app/server/requirements.txt

COPY server/ /app/server/
COPY server/nginx.conf /etc/nginx/nginx.conf
COPY server/static/ /usr/share/nginx/html/

RUN chmod +x /app/server/start.sh
EXPOSE 80
CMD ["/app/server/start.sh"]
