# Build context is the repo root so the web UI ships in the same image.
FROM python:3.13-slim
WORKDIR /app/agent
COPY agent/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY agent/app ./app
COPY agent/migrations ./migrations
COPY web /app/web
RUN useradd --system --uid 10001 wagent && mkdir -p /data/files && chown wagent /data/files
USER wagent
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
