#!/bin/sh
set -e
echo "Applying database migrations..."
alembic upgrade head
echo "Starting API + monitoring scheduler..."
# One worker: the scheduler lives in this process. More workers would still be safe
# (checks are leased in the database) but would only waste resources.
exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000 --workers 1 --proxy-headers
