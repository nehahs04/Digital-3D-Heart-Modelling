# Stage 1: Build the React + Three.js frontend
FROM node:20-alpine AS frontend-builder
WORKDIR /app/website
COPY website/package*.json ./
RUN npm ci
COPY website/ ./
RUN npm run build

# Stage 2: Python FastAPI backend + static frontend serving
FROM python:3.12-slim
WORKDIR /app

# System packages needed for scientific / mesh / OpenGL-headless operations
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libgl1 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# Install CPU-only PyTorch first to keep image compact, then remaining backend deps
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

# Copy application source (includes backend/, reference models, and dataset/ if present)
COPY backend/ /app/backend/
COPY --from=frontend-builder /app/website/dist /app/website/dist

# Ensure required runtime directories exist, pre-train native sklearn models, and set writable permissions
RUN mkdir -p /app/backend/uploads /app/backend/outputs /app/dataset/HVSMR/cropped/cropped \
    && python -c "from backend.services.septal_defect import train_models; train_models()" \
    && chmod -R 777 /app/backend/uploads /app/backend/outputs /app/backend/model /app/dataset

ENV PYTHONUNBUFFERED=1
ENV PORT=7860

EXPOSE 7860

CMD ["sh", "-c", "uvicorn backend.app:app --host 0.0.0.0 --port ${PORT:-7860}"]
