FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# Звичайний користувач (не root) і папка для бази
RUN useradd --create-home --uid 1000 app \
    && mkdir /data \
    && chown app:app /data

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Код лежить у папках app/ і tools/, але в образі всі .py-файли зводяться в одну папку /app
# (бот імпортує модулі напряму: from client import ...). Секрети й база сюди не потрапляють: див. .dockerignore.
COPY . /src
RUN find /src -name '*.py' -not -path '*/venv/*' -exec cp {} /app/ \; && rm -rf /src

USER app
# Робоча папка = /data: база, debug-файли та результати probe потрапляють у том
WORKDIR /data
VOLUME /data

CMD ["python", "/app/bot.py"]
