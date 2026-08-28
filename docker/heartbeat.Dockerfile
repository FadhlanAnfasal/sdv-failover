FROM python:3.11-slim

WORKDIR /app

COPY docker/requirements/heartbeat.txt /app/requirements.txt

RUN pip install \
    --no-cache-dir \
    -r /app/requirements.txt

COPY src /app/src

CMD ["python","-m","src.heartbeat.runner"]
