FROM node:22-bookworm-slim AS ui
WORKDIR /ui
COPY ui/package.json ui/package-lock.json ./
RUN npm ci
COPY ui/ ./
RUN npm run test && npm run build
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DASHBOARD_DB=/data/history.sqlite
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY history ./history
COPY project_sources.py .
COPY api.py agent_details.py direct_history.py direct_projects.py .
COPY --from=ui /ui/dist ./ui
RUN useradd --system --uid 10001 dashboard
USER 10001
EXPOSE 8080
STOPSIGNAL SIGTERM
CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1", "--timeout-graceful-shutdown", "10"]
