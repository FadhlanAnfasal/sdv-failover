FROM python:3.11-slim

WORKDIR /app

COPY docker/requirements/vehicle-service.txt /app/requirements.txt

RUN pip install --no-cache-dir -r /app/requirements.txt

COPY src /app/src

EXPOSE 8000

CMD ["uvicorn", "src.vehicle_service.app:app", "--host", "0.0.0.0", "--port", "8000"]
