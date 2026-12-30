#!/bin/sh

# Run Flower in the foreground. Started by supervisor (supervisord.conf).
# A script is used so the shell, not supervisor, expands the Redis credentials.

set -e

# Never run Flower without authentication.
if [ -z "$FLOWER_USER" ] || [ -z "$FLOWER_PASSWORD" ]; then
    echo "FLOWER_USER and FLOWER_PASSWORD must be set to run Flower" >&2
    exit 1
fi

# Flower splits the option on commas, and the user from the password on the
# first colon.
case "$FLOWER_USER" in
    *[,:]*) echo "FLOWER_USER must not contain ',' or ':'" >&2; exit 1 ;;
esac
case "$FLOWER_PASSWORD" in
    *,*) echo "FLOWER_PASSWORD must not contain ','" >&2; exit 1 ;;
esac

# Passed through the environment to keep the password out of the process list.
export FLOWER_BASIC_AUTH="$FLOWER_USER:$FLOWER_PASSWORD"

REDIS_URL="redis://default:$REDIS_PASSWORD@$REDIS_HOST"

cd /home/web/django_project
exec celery -A core --broker="$REDIS_URL" flower \
    --port=8080 \
    --url_prefix=/flower \
    --auto_refresh=False \
    --broker_api="$REDIS_URL"
