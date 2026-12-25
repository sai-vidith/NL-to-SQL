FROM node:24-slim AS screen
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/nexus ./nexus
COPY --from=screen /src/dist ./screen
RUN useradd --create-home nexus && mkdir /data && chown nexus /data
USER nexus
ENV NEXUS_DATA=/data NEXUS_FRONTEND=/app/screen
VOLUME /data
EXPOSE 8000
CMD ["uvicorn", "nexus.api:app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
