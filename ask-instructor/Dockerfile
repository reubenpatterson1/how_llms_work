FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 ASK_DATA_DIR=/data
WORKDIR /app
COPY requirements.txt requirements-gpu.txt ./
RUN pip install -r requirements.txt -r requirements-gpu.txt
COPY tools/check_av.py /tmp/check_av.py
RUN python /tmp/check_av.py
ENV LD_LIBRARY_PATH=/usr/local/lib/python3.12/site-packages/nvidia/cublas/lib:/usr/local/lib/python3.12/site-packages/nvidia/cudnn/lib
COPY ask_service ./ask_service
EXPOSE 8443
CMD ["gunicorn", "--bind", "0.0.0.0:8443", "--workers", "1", "--threads", "8", "--timeout", "120", "--certfile", "/data/tls/cert.pem", "--keyfile", "/data/tls/key.pem", "ask_service.wsgi:app"]
