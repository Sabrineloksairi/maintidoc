# Image de démonstration MaintiDoc (API FastAPI + interface Streamlit de l'agent), CPU.
# Construite par : docker compose --profile demo up -d --build
# Le modèle vision-langage n'est PAS dans l'image : Ollama tourne sur l'hôte (ou Qwen2.5-VL-7B sur Colab).
FROM python:3.12-slim-bookworm

RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-fra \
        libgl1 libglib2.0-0 git && rm -rf /var/lib/apt/lists/*

WORKDIR /app
# PyTorch CPU d'abord (évite les bibliothèques CUDA, plusieurs Go), puis les versions figées du projet.
COPY requirements.txt .
RUN pip install --no-cache-dir torch==2.5.1 torchvision==0.20.1 --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements.txt

COPY src ./src
COPY app ./app
COPY config ./config
COPY prompts ./prompts
COPY scripts ./scripts
COPY corpus ./corpus

# Utilisateur non privilégié ; data/, models/ et le cache Hugging Face sont montés en volumes.
RUN useradd --create-home maintidoc && mkdir -p /app/data /app/models /hf_cache \
    && chown -R maintidoc /app /hf_cache
USER maintidoc
ENV PYTHONUNBUFFERED=1 HF_HOME=/hf_cache TESSDATA_PREFIX=/usr/share/tesseract-ocr/5/tessdata
EXPOSE 8000 8501
