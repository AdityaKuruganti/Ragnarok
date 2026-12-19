# Packs your assistant and LaneSure's data into one container for Google Cloud Run or any container host.
FROM python:3.12-slim
# Tesseract reads scanned pages. Remove it if you use a vision model instead.
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY app/requirements.txt app/requirements.txt
RUN pip install --no-cache-dir --retries 10 --timeout 120 -r app/requirements.txt
# Embedding models get their own layer, before the code is copied, so code changes never re-download them.
ENV FASTEMBED_CACHE_PATH=/srv/.cache/fastembed
RUN python -c "from fastembed import TextEmbedding, SparseTextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5'); SparseTextEmbedding('Qdrant/bm25')"
COPY . .
# Warm-up: build the corpus and index now, not on the first request. Needs NO keys and makes NO model calls:
# every file is read from the committed .cache/extract (and .cache/llm) so the deployed app never spends quota.
RUN python app/warmup.py
# Set your keys (GEMINI_API_KEY, OPENROUTER_API_KEY) as secrets or environment variables on your host, never in this file.
ENV LLM_CHAIN="https://generativelanguage.googleapis.com/v1beta/openai/|gemini-3.5-flash-lite|GEMINI_API_KEY,https://generativelanguage.googleapis.com/v1beta/openai/|gemini-3.1-flash-lite|GEMINI_API_KEY,https://openrouter.ai/api/v1|google/gemma-4-31b-it:free|OPENROUTER_API_KEY,https://openrouter.ai/api/v1|google/gemma-4-26b-a4b-it:free|OPENROUTER_API_KEY"
ENV VISION_CHAIN="https://generativelanguage.googleapis.com/v1beta/openai/|gemini-3.5-flash-lite|GEMINI_API_KEY,https://generativelanguage.googleapis.com/v1beta/openai/|gemini-3.1-flash-lite|GEMINI_API_KEY,https://openrouter.ai/api/v1|google/gemma-4-31b-it:free|OPENROUTER_API_KEY"
ENV STT_PROVIDER="sarvam,gemini"
ENV SARVAM_STT_MODEL="saaras:v4"
ENV STT_CHAIN="https://generativelanguage.googleapis.com/v1beta/openai/|gemini-3.5-flash-lite|GEMINI_API_KEY"
CMD ["python", "app/app.py"]
