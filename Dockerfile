FROM python:3.13-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

RUN pip install --no-cache-dir "scipy==1.17.0" "numpy==2.4.4" && mkdir -p /data

COPY app ./app
COPY 数据 ./数据

ENV PORT=7860 DIET_SEED_DEMO=1
EXPOSE 7860
CMD ["sh", "-c", "python app/server.py --host 0.0.0.0 --port ${PORT} --public --no-browser --db /data/records.db"]
