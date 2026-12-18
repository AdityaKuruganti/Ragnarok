# Packs your assistant and LaneSure's data into one container for Google Cloud Run or any container host.
FROM python:3.12-slim
# Tesseract reads scanned pages. Remove it if you use a vision model instead.
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY app/requirements.txt app/requirements.txt
RUN pip install --no-cache-dir -r app/requirements.txt
COPY . .
# Warm-up: download the embedding models and build the corpus and index now, not on the first request.
ENV FASTEMBED_CACHE_PATH=/srv/.cache/fastembed
RUN python app/warmup.py
# Set your keys and LLM_CHAIN as secrets or environment variables on your host, never in this file.
ENV LLM_CHAIN="https://api.groq.com/openai/v1|openai/gpt-oss-120b|GROQ_API_KEY,https://api.groq.com/openai/v1|openai/gpt-oss-20b|GROQ_API_KEY,https://generativelanguage.googleapis.com/v1beta/openai/|gemini-2.5-flash|GEMINI_API_KEY,https://openrouter.ai/api/v1|google/gemma-3-27b-it:free|OPENROUTER_API_KEY"
CMD ["python", "app/app.py"]
