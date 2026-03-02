FROM python:3.11-slim

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc g++ && \
    rm -rf /var/lib/apt/lists/*

# Copy requirements first for layer caching
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Create data directories
RUN mkdir -p /app/data/cache /app/data/ai_models /app/data/ai_models_v8 /app/logs

# Expose dashboard port
EXPOSE 8080

# Run the trading bot
CMD ["python", "main.py"]
