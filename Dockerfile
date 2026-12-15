FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# A regular user (not root) and a folder for the database
RUN useradd --create-home --uid 1000 app \
    && mkdir /data \
    && chown app:app /data

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# The code lives in app/ and tools/, but in the image all .py files are gathered into one folder, /app
# (the bot imports modules directly: from client import ...). Secrets and the database never get here: see .dockerignore.
COPY . /src
RUN find /src -name '*.py' -not -path '*/venv/*' -exec cp {} /app/ \; && rm -rf /src

USER app
# Working folder = /data: the database, debug files and probe results end up in the volume
WORKDIR /data
VOLUME /data

CMD ["python", "/app/bot.py"]
