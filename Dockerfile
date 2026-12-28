ARG BASE_IMAGE=python:3.12-slim
FROM $BASE_IMAGE
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY requirements.txt .
ARG PIP_INDEX_URL=""
RUN if [ -n "$PIP_INDEX_URL" ]; then \
        pip install --no-cache-dir -r requirements.txt --index-url "$PIP_INDEX_URL"; \
    else \
        pip install --no-cache-dir -r requirements.txt; \
    fi
COPY app ./app
COPY static ./static
VOLUME ["/data"]
EXPOSE 8092
CMD ["python", "-m", "app.main"]
