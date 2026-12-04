FROM python:3.12-slim

# Send output straight to the logs instead of buffering it,
# and don't write .pyc files into the image.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Dependencies first: this layer is only rebuilt when requirements.txt changes.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# A user without admin rights to run the app.
RUN useradd --create-home appuser

COPY alembic.ini gunicorn.conf.py ./
COPY alembic ./alembic
COPY app ./app

# Everything from here on, including the app itself, runs as appuser.
USER appuser

EXPOSE 8000

# Gunicorn reads its settings from gunicorn.conf.py.
CMD ["gunicorn", "app.main:app"]