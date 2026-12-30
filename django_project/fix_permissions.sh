#!/bin/sh

# Prepare the container for the web user: create the secret key file and make
# the shared folders writable. Run as root, before the services drop to that
# user (entrypoint.sh, worker_entrypoint.sh, uwsgi_auth.conf).
# Exits with an error if a folder is still not writable afterwards.

set -e

APP_USER=web

if [ "$(id -u)" != "0" ]; then
    echo "fix_permissions: not root, nothing to do"
    exit 0
fi

as_app_user() {
    setpriv --reuid="$APP_USER" --regid="$APP_USER" --init-groups "$@"
}

# Creates a real file, because permission bits can be misleading on network
# shares.
can_write() {
    tmp_file=$(as_app_user mktemp "$1/.write-test-XXXXXX" 2>/dev/null) || return 1
    rm -f "$tmp_file"
}

# Folders near the top that the app user cannot use. Only two levels are
# checked, so a large tile cache does not slow down every start.
blocked_folders() {
    as_app_user find "$1" -maxdepth 2 -type d \
        \( ! -writable -o ! -executable \) -print 2>/dev/null || true
}

fix_folder() {
    if [ ! -d "$1" ]; then
        echo "fix_permissions: $1 does not exist, skipped"
        return 0
    fi

    if can_write "$1" && [ -z "$(blocked_folders "$1")" ]; then
        return 0
    fi

    echo "fix_permissions: changing the owner of $1 to $APP_USER"
    # -h: never follow a symlink out of the folder
    chown -Rh "$APP_USER:$APP_USER" "$1" || true

    if ! can_write "$1" || [ -n "$(blocked_folders "$1")" ]; then
        echo "fix_permissions: ERROR: $APP_USER cannot write to $1." \
            "Check the owner or the mount options of this volume." >&2
        exit 1
    fi
}

# The settings write core/settings/secret.py on first import, and the app user
# cannot write to the code folder
(cd /home/web/django_project && python -c 'import core.settings.utils')

# /tmp is shared with other services, so open it up instead of taking it over
if ! can_write /tmp; then
    chmod 1777 /tmp || true
    if ! can_write /tmp; then
        echo "fix_permissions: ERROR: $APP_USER cannot write to /tmp." \
            "Check the mount options of this volume." >&2
        exit 1
    fi
fi

# Files left behind by versions that ran as root
for name in django.log auth.log django.pid master_worker.log tile_worker.log \
    exporter_worker.log validation_worker.log; do
    if [ -f "/tmp/$name" ]; then
        chown -h "$APP_USER:$APP_USER" "/tmp/$name" || true
    fi
done

fix_folder /home/web/media
fix_folder "${AZURE_TEMP_DIRECTORY:-/home/web/media/tmp}"
fix_folder "${LAYER_TILES_PATH:-/opt/layer_tiles}"
fix_folder /opt/tegola_config
fix_folder /home/web/arcgis
