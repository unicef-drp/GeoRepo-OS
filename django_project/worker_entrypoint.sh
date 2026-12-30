#!/bin/sh

# Exit script in case of error
set -e

echo $"\n\n\n"
echo "-----------------------------------------------------"
echo "STARTING WORKER COMMAND $(date)"
echo "-----------------------------------------------------"

# cleanup any pymp- directories
rm -rf /tmp/pymp-* || true

# remove pids
rm -f /var/run/celery/tile.pid
rm -f /var/run/celery/validate.pid
rm -f /var/run/celery/exporter.pid

sh /home/web/django_project/fix_permissions.sh

# start workers and flower via supervisord
/usr/bin/supervisord -c /supervisord.conf

echo "-----------------------------------------------------"
echo "FINISHED WORKER COMMAND --------------------------"
echo "-----------------------------------------------------"
