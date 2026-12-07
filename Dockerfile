FROM python:3.10-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --default-timeout=100 --no-cache-dir -r requirements.txt

COPY framework/ ./framework/
COPY dashboard.py .

RUN touch metrics.csv framework_status.json dashboard_audit.log

# Default: auto-discover containers
# Override with: -e HECF_TARGETS="bench-json,other-app"
ENV HECF_TARGETS=""

CMD ["python", "-m", "framework.main"]