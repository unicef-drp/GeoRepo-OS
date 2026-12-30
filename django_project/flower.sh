#!/bin/sh

# Run Flower in the foreground. Started by supervisor (supervisord.conf).
# A script is used so the shell, not supervisor, expands the Redis credentials.

set -e

REDIS_URL="redis://default:$REDIS_PASSWORD@$REDIS_HOST"

cd /home/web/django_project
exec celery -A core --broker="$REDIS_URL" flower \
    --port=8080 \
    --url_prefix=/flower \
    --auto_refresh=False \
    --broker_api="$REDIS_URL"
