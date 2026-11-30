FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 KNOWLEDGE_DB=/data/knowledge.sqlite3
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY navigator ./navigator
RUN python -m pip install --no-cache-dir .
RUN useradd --uid 10001 --create-home navigator && mkdir -p /data && chown navigator:navigator /data
USER navigator
VOLUME /data
EXPOSE 8000
CMD ["uvicorn", "navigator.main:app", "--host", "0.0.0.0", "--port", "8000"]
