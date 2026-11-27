FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py sentiment.py minimax_sentiment.py wall_agent.py ./
COPY static ./static
ENV HOST=0.0.0.0 PORT=8000 WALL_DB=/app/data/wall.sqlite3
VOLUME ["/app/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\", \"8000\")}/healthz', timeout=2)"
CMD ["python", "app.py"]
