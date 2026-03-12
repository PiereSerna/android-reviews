FROM python:3.11-slim

RUN apt-get update && apt-get install -y \
    android-tools-adb \
    tesseract-ocr \
    tesseract-ocr-spa \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY api.py .
COPY review_worker.py .

RUN pip install --no-cache-dir fastapi uvicorn[standard]

EXPOSE 8000

RUN mkdir -p /root/.android
COPY adbkey /root/.android/adbkey
COPY adbkey.pub /root/.android/adbkey.pub

CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8000"]
