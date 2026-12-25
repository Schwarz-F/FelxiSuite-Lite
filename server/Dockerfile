FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt /tmp/server-requirements.txt
RUN pip install --no-cache-dir -r /tmp/server-requirements.txt     && useradd --system --uid 10001 --create-home sortware
COPY . /app/server
USER sortware
CMD ["python", "-m", "server", "serve"]
