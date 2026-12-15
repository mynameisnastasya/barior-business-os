FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -u 10001 -m -s /usr/sbin/nologin barior && mkdir -p /app/data && chown barior:barior /app/data
COPY . .
ENV PYTHONUNBUFFERED=1 BARIOR_HOST=0.0.0.0 BARIOR_PORT=8080
EXPOSE 8080
USER barior
CMD ["python","server.py"]
