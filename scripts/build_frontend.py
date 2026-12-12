"""Prepara a pasta frontend/ para publicar no App Service do frontend.

Copia os arquivos estáticos (static/) para frontend/static, porque o frontend publicado não
enxerga a pasta do backend. Rode antes de compactar/publicar o frontend:
    python scripts/build_frontend.py
"""
import shutil
from pathlib import Path

root = Path(__file__).resolve().parent.parent
src, dst = root / "static", root / "frontend" / "static"
if dst.exists():
    shutil.rmtree(dst)
shutil.copytree(src, dst)
n = sum(1 for p in dst.rglob("*") if p.is_file())
print(f"{n} arquivos copiados para {dst.relative_to(root)}")
