"""
Gunicorn settings for the converter.

Gunicorn loads ./gunicorn.conf.py automatically when started from the repository
root, as the chemotion-bakery image and the systemd unit are. Command-line flags
and GUNICORN_CMD_ARGS still override these values.
"""
import os

# Gunicorn itself ignores the GUNICORN_TIMEOUT variable the deployments set, and
# would fall back to 30 s. /mofid needs longer (MOFID_TIMEOUT, default 120 s).
timeout = int(os.getenv('GUNICORN_TIMEOUT', '180'))


def post_worker_init(worker):
    """Passes the worker timeout in effect to the app, so /mofid stays below it."""
    os.environ['CONVERTER_WORKER_TIMEOUT'] = str(worker.cfg.timeout)
