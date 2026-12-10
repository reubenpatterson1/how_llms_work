FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 ASK_DATA_DIR=/data
WORKDIR /app
COPY requirements.txt requirements-gpu.txt ./
RUN pip install -r requirements.txt -r requirements-gpu.txt
RUN python -c "import inspect, av; assert 'metadata_errors' in inspect.signature(av.open).parameters, 'PyAV is incompatible with faster-whisper: pin av in requirements-gpu.txt'"
ENV LD_LIBRARY_PATH=/usr/local/lib/python3.12/site-packages/nvidia/cublas/lib:/usr/local/lib/python3.12/site-packages/nvidia/cudnn/lib
COPY ask_service ./ask_service
EXPOSE 8443
CMD ["gunicorn", "--bind", "0.0.0.0:8443", "--workers", "1", "--threads", "8", "--timeout", "120", "--certfile", "/data/tls/cert.pem", "--keyfile", "/data/tls/key.pem", "ask_service.wsgi:app"]
