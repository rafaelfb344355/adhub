#!/bin/sh
# Subida no Render: copia a base pronta do build para o disco temporário e abre o servidor.
# Sem a cópia do build, cria a demonstração na hora (lento no plano Free, mas funciona).
DEMO_DB="${DEMO_DB:-/tmp/adhub.db}"                # o mesmo arquivo de DATABASE_URL
if [ ! -f "$DEMO_DB" ]; then
  if [ -f instance/demo/adhub.db ]; then
    cp instance/demo/adhub.db "$DEMO_DB.tmp" && mv "$DEMO_DB.tmp" "$DEMO_DB"
  else
    flask --app app seed-demo
  fi
fi
exec sh startup.sh
