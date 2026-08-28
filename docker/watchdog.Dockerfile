FROM python:3.11-slim

WORKDIR /app

COPY docker/requirements/watchdog.txt /app/requirements.txt

RUN pip install --no-cache-dir -r /app/requirements.txt

COPY src /app/src

ENV PYTHONUNBUFFERED=1

EXPOSE 9999/udp

CMD ["python", "-m", "src.watchdog.watchdog"]
