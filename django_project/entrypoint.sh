#!/bin/sh

# Exit script in case of error
set -e

echo $"\n\n\n"
echo "-----------------------------------------------------"
echo "STARTING DJANGO ENTRYPOINT $(date)"
echo "-----------------------------------------------------"

# Run NPM
# cd /home/web/django_project/dashboard
# echo "Installing FrontEnd libraries..."
# npm install --legacy-peer-deps
# echo "Building FrontEnd..."
# npm run build-react

# Run initialization
cd /home/web/django_project
echo 'Running initialize.py...'
python -u initialize.py
python manage.py migrate

# After initialize.py, which creates media folders as root
sh /home/web/django_project/fix_permissions.sh

echo "-----------------------------------------------------"
echo "FINISHED DJANGO ENTRYPOINT $(date)"
echo "-----------------------------------------------------"

# Run the CMD
exec "$@"