"""Rotinas periódicas (alertas e resumos por e-mail) e um agendador interno opcional.

Em produção há duas formas de rodar as rotinas a cada hora:
1. Agendador externo chamando os comandos `flask alerts-run` e `flask notifications-send`.
2. INTERNAL_SCHEDULER=true: uma thread dentro do próprio backend. Pensado para o cenário de
   UMA instância (App Service com SQLite em /home). Uma trava de arquivo impede que dois workers
   do mesmo servidor rodem a rotina ao mesmo tempo; com várias instâncias, use a opção 1.
"""
import logging
import os
import threading
import time

log = logging.getLogger("adhub.scheduler")


def run_alerts() -> int:
    from flask import g
    from sqlalchemy import select

    from database.connection import get_session
    from database.models import Workspace
    from database.rls import refresh as rls_refresh
    from services import alert_service
    total = 0
    for ws_id, owner in get_session().execute(select(Workspace.id, Workspace.owner_id).order_by(Workspace.id)).all():
        g.rls_user_id = owner                   # RLS: avalia como o dono do workspace
        rls_refresh(get_session())
        try:
            total += alert_service.refresh(ws_id, force=True).get("created", 0)
        except Exception:
            get_session().rollback()
            log.exception("Falha ao reavaliar alertas do workspace %s", ws_id, extra={"event": "scheduler_alerts_failed"})
    return total


def run_digests() -> dict:
    from services import notification_service
    return notification_service.run_digests()


def _tick(app):
    import fcntl
    lock_path = os.path.join(app.config.get("SCHEDULER_LOCK_DIR") or app.instance_path, "adhub-scheduler.lock")
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    with open(lock_path, "w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return                              # outro worker já está rodando
        with app.app_context():                 # a sessão do banco é fechada ao sair do contexto
            try:
                created = run_alerts()
                st = run_digests()
                log.info("Rotina periódica: %s alerta(s) novo(s); %s resumo(s)", created, st["emails"],
                         extra={"event": "scheduler_tick"})
            except Exception:
                log.exception("Rotina periódica falhou", extra={"event": "scheduler_failed"})


def start(app):
    if app.config.get("TESTING") or app.extensions.get("adhub_scheduler"):
        return
    minutes = max(5, int(app.config.get("SCHEDULER_INTERVAL_MIN", 60)))

    def loop():
        time.sleep(60)                          # deixa o servidor subir antes da primeira rodada
        while True:
            _tick(app)
            time.sleep(minutes * 60)

    t = threading.Thread(target=loop, name="adhub-scheduler", daemon=True)
    t.start()
    app.extensions["adhub_scheduler"] = t
    log.info("Agendador interno ativo (a cada %s min)", minutes, extra={"event": "scheduler_started"})
