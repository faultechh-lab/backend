#!/bin/sh
set -eu
python manage.py migrate --noinput
# One scheduler per container, independent of the number of Gunicorn workers.
(
    while true; do
        python manage.py sync_membership_expiry --schedule || echo "Membership scheduler stopped" >&2
        sleep 10
    done
) &
exec gunicorn backend.wsgi:application --bind 0.0.0.0:8000
