# Build context is the repo root so the web UI ships in the same image.
FROM python:3.13-slim
WORKDIR /app/agent
COPY agent/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY agent/app ./app
COPY agent/migrations ./migrations
COPY web /app/web
# uid 1000 = the gateway's node user, so both can write the shared files volume
RUN groupadd --system --gid 1000 wagent && useradd --system --uid 1000 --gid 1000 wagent && mkdir -p /data/files && chown wagent /data/files
USER wagent
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
