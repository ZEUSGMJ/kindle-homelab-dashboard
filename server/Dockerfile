FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --requirement /app/requirements.txt

COPY server/dotenv_loader.py /app/dotenv_loader.py
COPY server/render_dashboard.py /app/render_dashboard.py
COPY server/serve_dashboard.py /app/serve_dashboard.py
COPY server/generate_demo.py /app/generate_demo.py
COPY server/test_dashboard.py /app/test_dashboard.py
COPY server/assets/icons /app/assets/icons

ENV OUTPUT_DIR="/app/output"

RUN mkdir -p /app/output

EXPOSE 8070

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8070/healthz', timeout=2).read()"

CMD ["python", "/app/serve_dashboard.py"]
