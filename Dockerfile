# The Streamlit Cloud alternative: one container, the SQLite file on a volume.
#   docker build -t deel-signal . && docker run -p 8501:8501 --env-file .env -v deel_var:/app/var deel-signal
FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY . .
RUN uv sync --locked --no-dev && useradd --create-home app && mkdir -p var && chown app var
USER app
EXPOSE 8501
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8501/_stcore/health')"
CMD ["uv", "run", "--no-sync", "streamlit", "run", "deel_signal/app/streamlit_app.py", \
     "--server.address=0.0.0.0", "--server.headless=true"]
