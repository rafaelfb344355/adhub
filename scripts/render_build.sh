#!/bin/sh
# Build do Render: instala as dependências e deixa a base de demonstração pronta na imagem.
# Importar a planilha e calcular alertas e modelos consome cerca de 16 s de CPU. No plano Free (0,1 CPU)
# isso rodava a cada vez que o app acordava e o primeiro acesso esperava de 4 a 5 minutos.
# Aqui o cálculo roda uma vez por deploy; a subida (render_start.sh) só copia o resultado.
set -e
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1    # ver startup.sh
pip install -r requirements.txt
rm -rf instance/demo
mkdir -p instance/demo
DATABASE_URL="sqlite:///$(pwd)/instance/demo/adhub.db" UPLOAD_FOLDER="$(pwd)/instance/demo/uploads" \
  flask --app app seed-demo > instance/demo/seed.log 2>&1 || true
cat instance/demo/seed.log
if ! grep -q "criada com" instance/demo/seed.log; then
  echo "Base de demonstração não preparada no build: a subida vai tentar de novo."
  rm -f instance/demo/adhub.db
fi
