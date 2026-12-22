FROM python:3.11-slim

# Hugging Face Spaces (Docker) runs as user 1000 and expects port 7860
RUN useradd -m -u 1000 user
USER user
ENV PATH="/home/user/.local/bin:$PATH" \
    DB_PATH=/tmp/assistant.db \
    APP_TZ=Asia/Karachi

WORKDIR /home/user/app
COPY --chown=user requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --chown=user . .

EXPOSE 7860
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "7860"]
