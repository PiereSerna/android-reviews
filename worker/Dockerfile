FROM python:3.11-slim

RUN apt-get update && apt-get install -y \
    tesseract-ocr \
    tesseract-ocr-spa \
    android-tools-adb \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY review_worker.py .

RUN pip install --no-cache-dir requests

CMD ["python3", "review_worker.py"]
