FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN groupadd --system app && useradd --system --gid app app
COPY --chown=app:app ai_extractor ./ai_extractor

USER app
CMD ["python", "-m", "ai_extractor.listener"]
