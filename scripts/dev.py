"""Desenvolvimento com um comando, já no formato de produção (frontend separado do backend):
    python scripts/dev.py
Sobe o backend em http://127.0.0.1:5000 e o frontend em http://127.0.0.1:8000 (abra este).
Para o modo simples de sempre, continue usando: flask --app app run
"""
import os
import secrets
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
secret = os.environ.get("FRONTEND_SHARED_SECRET") or secrets.token_urlsafe(32)
env = {**os.environ, "FRONTEND_SHARED_SECRET": secret}
backend = subprocess.Popen([sys.executable, "-m", "flask", "--app", "app:create_app()", "run", "--port", "5000"],
                           cwd=root, env=env)
frontend = subprocess.Popen([sys.executable, "app.py"], cwd=root / "frontend",
                            env={**env, "BACKEND_URL": "http://127.0.0.1:5000", "PORT": "8000"})
print("\nAbra http://127.0.0.1:8000  (Ctrl+C para parar)\n")
try:
    backend.wait()
except KeyboardInterrupt:
    pass
finally:
    for p in (frontend, backend):
        p.terminate()
