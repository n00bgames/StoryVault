FROM python:3.12-slim
WORKDIR /app
ENV DB_PATH=/data/storyvault.db PORT=8000 PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt && mkdir -p /data && chown 10001:10001 /data
COPY app.py ./
COPY static/ ./static/
USER 10001:10001
EXPOSE 8000
CMD ["python", "app.py"]
