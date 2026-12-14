# Repo-root Dockerfile so hosts that build from the repository root (e.g. Render with no Root Directory set) work.
# The app lives in magicpin-ai-challenge/; magicpin-ai-challenge/Dockerfile is the same build for a subfolder root.
FROM python:3.12-slim
WORKDIR /app
COPY magicpin-ai-challenge/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY magicpin-ai-challenge/bot.py magicpin-ai-challenge/conversation_handlers.py ./
COPY magicpin-ai-challenge/vera ./vera
ENV PORT=8080
# one worker: all conversation/context state lives in process memory
CMD ["sh", "-c", "uvicorn bot:app --host 0.0.0.0 --port ${PORT} --workers 1"]
