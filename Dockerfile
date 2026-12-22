FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 KNOWLEDGE_DB=/data/knowledge.sqlite3
WORKDIR /app
COPY requirements.lock requirements-dev.lock ./
RUN python -m pip install --no-cache-dir --timeout 120 --retries 8 --index-url https://mirrors.aliyun.com/pypi/simple/ -r requirements.lock
COPY pyproject.toml README.md LICENSE ./
COPY navigator ./navigator
COPY knowledge_navigator ./knowledge_navigator
COPY knowledge_navigator_agent ./knowledge_navigator_agent
RUN python -m pip install --no-deps --no-build-isolation .
RUN useradd --uid 10001 --create-home navigator && mkdir -p /data && chown navigator:navigator /data
USER navigator
VOLUME /data
EXPOSE 8000
CMD ["uvicorn", "navigator.main:app", "--host", "0.0.0.0", "--port", "8000"]
