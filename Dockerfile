# LI-Match AI - Google Cloud Run container
# Build context: repository root (Mikha-07/workshop2)
# Flask application and requirements live in ./Code.

FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/opt/huggingface \
    PORT=8080

WORKDIR /app

# Install CPU-only PyTorch first so requirements.txt does not pull a CUDA build.
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu "torch>=2.0"

# Install the complete application dependencies.
COPY Code/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

# Install the small English spaCy model used by CV extraction.
RUN python -m spacy download en_core_web_sm

# Copy the Flask application, templates, static files and supporting modules.
COPY Code/ /app/Code/
WORKDIR /app/Code/

# Select the fine-tuned BGE model by default in the container. Unset it (or set
# SKILLMATCH_MODEL=BAAI/bge-small-en-v1.5) to fall back to the base model.
ENV SKILLMATCH_MODEL=models/bge_limatch

# Bake the base and the fine-tuned BGE models into the image so the first live
# request does not need to download anything from Hugging Face. They are still
# loaded lazily by skillmatch.py. Paths are relative to /app/Code.
RUN cd /app/Code && python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('BAAI/bge-small-en-v1.5', device='cpu'); SentenceTransformer('models/bge_limatch', device='cpu')"

# Cloud Run supplies PORT. One worker avoids loading a separate BGE model
# copy per worker; threads allow the Flask app to serve requests efficiently.
CMD exec gunicorn --bind ":$PORT" --workers 1 --threads 8 --timeout 300 app:app
