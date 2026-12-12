#!/bin/sh
# Comando de inicialização do App Service do BACKEND (Configuração > Geral > Comando de inicialização):
#   sh startup.sh
# As migrações do banco rodam sozinhas na subida (AUTO_MIGRATE=true, padrão).
# 1 worker com threads: o limite de tentativas de login e as travas de alertas ficam em memória do processo.
exec gunicorn --bind=0.0.0.0:${PORT:-8000} --workers ${WEB_CONCURRENCY:-1} --threads ${GUNICORN_THREADS:-4} \
  --timeout 600 --access-logfile - --error-logfile - wsgi:app
