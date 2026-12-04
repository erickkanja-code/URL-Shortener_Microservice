"""Gunicorn settings for running the API in production.

Gunicorn is a process manager: it starts several worker processes and keeps
them running. Each worker is a Uvicorn server running the FastAPI app, so
the app code is exactly the same as with plain Uvicorn.

Start with:  gunicorn app.main:app
(Gunicorn reads this file automatically from the current folder.)
"""

import os

from app.core.logging import logging_config

# Listen on every network interface inside the container, on port 8000.
bind = "0.0.0.0:8000"

# How many worker processes to run. Each one handles requests on its own,
# so more workers use more CPU cores. Set WEB_CONCURRENCY to change it.
workers = int(os.getenv("WEB_CONCURRENCY", "2"))

# Run each worker as a Uvicorn server: FastAPI is an ASGI app, and Gunicorn's
# default workers only understand WSGI apps (such as Django or Flask).
worker_class = "uvicorn_worker.UvicornWorker"

# Restart a worker that stops responding for 30 seconds.
timeout = 30
# On shutdown or restart, give workers 30 seconds to finish their requests.
graceful_timeout = 30
# Keep idle client connections open for 5 seconds, to be reused.
keepalive = 5

# Replace each worker after about 1000 requests, so a slow memory leak can
# never grow without limit. The jitter stops all workers restarting at once.
max_requests = 1000
max_requests_jitter = 100

# Log Gunicorn's own messages as JSON, like the rest of the app.
logconfig_dict = logging_config()

# Gunicorn 27+ opens a control socket in the user's home folder for its
# admin command-line tool. This app doesn't use it, so turn it off.
control_socket_disable = True