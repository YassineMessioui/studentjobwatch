FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml README.md ./
COPY jobwatch ./jobwatch
COPY examples ./examples
RUN pip install --no-cache-dir .
ENV DATA_DIR=/app/data CONFIG_PATH=/app/config.yaml
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 CMD ["jobwatch", "healthcheck"]
CMD ["jobwatch", "serve", "--host", "0.0.0.0", "--port", "8000", "--with-scheduler"]
