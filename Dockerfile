# ReelScribe image: CPU by default, uses an NVIDIA GPU when run with --gpus all.
#   docker build -t reelscribe .
#   docker run -d --name reelscribe --env-file .env -p 127.0.0.1:8795:8795 -v reelscribe-cache:/app/cache reelscribe
FROM python:3.13-slim

# ffmpeg for frames and audio; prlimit (util-linux) caps download size
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg util-linux \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Whisper small (language detection) and large-v3-turbo (transcripts), about 2 GB, baked into the image.
# The optional Hinglish model is not included: mount it at /app/model-hinglish (see README).
RUN hf download Systran/faster-whisper-small --local-dir model \
    && hf download mobiuslabsgmbh/faster-whisper-large-v3-turbo --local-dir model-turbo \
    && rm -rf /root/.cache model/.cache model-turbo/.cache

COPY reelscribe.py .
RUN useradd --create-home --uid 1000 reelscribe && mkdir cache work && chown reelscribe cache work
USER reelscribe

# 0.0.0.0 inside the container only; publish it on the host as 127.0.0.1:8795 (or a private address)
ENV REELSCRIBE_HOST=0.0.0.0 REELSCRIBE_PORT=8795 HF_HUB_OFFLINE=1 OMP_NUM_THREADS=2 PYTHONUNBUFFERED=1
EXPOSE 8795
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8795/health')"
CMD ["python", "reelscribe.py"]
