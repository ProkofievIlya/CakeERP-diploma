FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 ANALYTICS_DB_PATH=/app/data/analytics.sqlite3
WORKDIR /app
# DEV=1 (docker-compose.yml): plus test and developer tools (debug toolbar, silk); production images stay lean
ARG DEV=0
COPY requirements.txt requirements-dev.txt ./
RUN pip install --no-cache-dir -r requirements.txt && \
    if [ "$DEV" = "1" ]; then pip install --no-cache-dir -r requirements-dev.txt; fi
COPY . .
RUN useradd --create-home app && mkdir -p /app/staticfiles /app/data && chown -R app /app
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://localhost:' + os.environ.get('PORT', '8000') + '/api/health/', timeout=4)"
CMD ["/app/entrypoint.sh"]
