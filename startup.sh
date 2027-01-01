#!/bin/sh
# Comando de inicialização do App Service do BACKEND (Configuração > Geral > Comando de inicialização):
#   sh startup.sh
# As migrações do banco rodam sozinhas na subida (AUTO_MIGRATE=true, padrão).
# 1 worker com threads: o limite de tentativas de login e as travas de alertas ficam em memória do processo.
# Uma thread por cálculo numérico: com várias, as bibliotecas de álgebra (OpenBLAS e OpenMP) gastam mais que o dobro da CPU
# esperando umas pelas outras e não terminam antes. Numa máquina com pouca CPU, isso vira espera na tela.
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}" OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-1}"
exec gunicorn --bind=0.0.0.0:${PORT:-8000} --workers ${WEB_CONCURRENCY:-1} --threads ${GUNICORN_THREADS:-4} \
  --timeout 600 --access-logfile - --error-logfile - wsgi:app
