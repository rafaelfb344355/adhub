#!/bin/sh
# Comando de inicialização do App Service do FRONTEND (Configuração > Geral > Comando de inicialização):
#   sh startup.sh
exec gunicorn --bind=0.0.0.0:${PORT:-8000} --workers ${WEB_CONCURRENCY:-2} --threads 8 --timeout 330 \
  --access-logfile - --error-logfile - wsgi:app
