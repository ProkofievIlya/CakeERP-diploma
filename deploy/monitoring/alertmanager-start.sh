#!/bin/sh
# Starts Alertmanager with the e-mail settings from .env (docker-compose.monitoring.yml, docs/MONITORING.md).
set -eu
: "${ALERT_EMAIL_TO:?ALERT_EMAIL_TO is empty: whom to e-mail the alerts}"
: "${EMAIL_HOST:?EMAIL_HOST is empty: SMTP server for the alerts}"
umask 077
printf '%s' "${EMAIL_HOST_PASSWORD:-}" > /tmp/smtp_password
# DEFAULT_FROM_EMAIL may be "Name <address>"; Alertmanager wants the address itself
from=$(printf '%s' "${DEFAULT_FROM_EMAIL:-${EMAIL_HOST_USER:-}}" | sed 's/.*<\(.*\)>.*/\1/')
sed -e "s|__ALERT_EMAIL_TO__|${ALERT_EMAIL_TO}|" \
    -e "s|__ALERT_EMAIL_FROM__|${from}|" \
    -e "s|__EMAIL_HOST__|${EMAIL_HOST}|" \
    -e "s|__EMAIL_PORT__|${EMAIL_PORT:-587}|" \
    -e "s|__EMAIL_HOST_USER__|${EMAIL_HOST_USER:-}|" \
    /etc/alertmanager/template.yml > /tmp/alertmanager.yml
exec /bin/alertmanager --config.file=/tmp/alertmanager.yml --storage.path=/alertmanager
