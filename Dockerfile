FROM python:3.11-slim

# git for cloning, ripgrep powers search_code
RUN apt-get update && apt-get install -y --no-install-recommends git ripgrep \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml ./
RUN pip install --no-cache-dir .

COPY app ./app
RUN mkdir -p data

CMD ["python", "-m", "app.main"]
