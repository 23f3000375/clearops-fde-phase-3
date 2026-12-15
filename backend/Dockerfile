FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=7860

WORKDIR /srv

# Non-root user compatible with Hugging Face Spaces (uid 1000) and Render
RUN useradd -m -u 1000 clearops

COPY requirements.txt /srv/requirements.txt
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r /srv/requirements.txt

COPY app /srv/app
RUN chown -R clearops:clearops /srv

USER clearops

EXPOSE 7860

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860}"]
