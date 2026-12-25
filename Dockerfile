FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
# libexpat1: richiesta dal wheel di rasterio (GDAL), assente in python:slim
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY mcplan ./mcplan
# trasmettitori verificati a mano, letti da ogni calcolo
COPY config/transmitters.toml ./config/transmitters.toml
# repeater spostati: le osservazioni del bot precedenti non valgono
COPY config/moved_repeaters.toml ./config/moved_repeaters.toml
# cache/ (DEM, OSM, WorldCover, solare, nodi) e out/ (calcoli) sono volumi
USER 1000:1000
EXPOSE 8099
CMD ["uvicorn", "mcplan.webapp:app", "--host", "0.0.0.0", "--port", "8099"]
