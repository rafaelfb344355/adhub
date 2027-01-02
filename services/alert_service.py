"""Persistência dos alertas: configuração por workspace, avaliação, deduplicação, cooldown,
resolução (manual e automática) e histórico.

- Um alerta aberto por (workspace, fingerprint = categoria + entidade + métrica). Reavaliar
  atualiza o mesmo registro (valores, período, ocorrências) em vez de duplicar.
- Resolvido manualmente: a mesma condição só gera alerta novo depois do cooldown da categoria.
- Se a condição deixa de existir na reavaliação, o alerta é resolvido automaticamente
  ("resolution = auto"), e o histórico mostra isso.
- A avaliação roda quando os dados, as regras ou as metas mudam, ou a cada 15 minutos ao consultar a lista, ao
  forçar ("Reavaliar agora") e pelo comando `flask alerts-run` (agendável).
"""
from __future__ import annotations

import hashlib
import logging
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from database.connection import get_session
from database.models import Alert, AlertRule, AlertRun
from database.repositories import GoalRepository, ModelResultRepository
from services import alert_engine as eng
from services import metrics
from services.dashboard_service import load_context
from services.filters import FilterSpec
from services.numbers import parse_number

log = logging.getLogger("adhub.alerts")
STALE_AFTER = timedelta(minutes=15)
_LOCKS: dict[int, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(workspace_id: int) -> threading.Lock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(workspace_id, threading.Lock())
SEVERITIES = ("low", "medium", "high", "critical")


class Invalid(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc)


def _aware(dt):
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# --------------------------------------------------------------------------- configuração

def config(workspace_id: int) -> dict:
    rows = {r.category: r for r in get_session().scalars(select(AlertRule).where(AlertRule.workspace_id == workspace_id))}
    cfg = {"window_days": 30}
    window = rows.get("_window")
    if window and window.threshold in eng.WINDOWS:
        cfg["window_days"] = int(window.threshold)
    for cat, (kind, thr, sev, cool, label, thr_label) in eng.CATEGORIES.items():
        r = rows.get(cat)
        cfg[cat] = {"category": cat, "kind": kind, "label": label, "threshold_label": thr_label,
                    "enabled": r.enabled if r else True,
                    "threshold": r.threshold if r and r.threshold is not None else thr,
                    "default_threshold": thr,
                    "severity": (r.severity if r and r.severity else sev), "default_severity": sev,
                    "cooldown_hours": r.cooldown_hours if r and r.cooldown_hours is not None else cool}
    return cfg


def save_config(workspace_id: int, user_id: int, body: dict) -> dict:
    s = get_session()
    existing = {r.category: r for r in s.scalars(select(AlertRule).where(AlertRule.workspace_id == workspace_id))}

    def row(cat):
        if cat not in existing:
            existing[cat] = AlertRule(workspace_id=workspace_id, category=cat)
            s.add(existing[cat])
        existing[cat].updated_by = user_id
        return existing[cat]

    if "window_days" in body:
        try:
            w = int(body["window_days"])
        except (TypeError, ValueError):
            raise Invalid("Janela inválida.")
        if w not in eng.WINDOWS:
            raise Invalid("A janela deve ser 7, 14 ou 30 dias.")
        row("_window").threshold = float(w)
    for cat, val in (body.get("categories") or {}).items():
        if cat not in eng.CATEGORIES or not isinstance(val, dict):
            raise Invalid(f"Categoria inválida: {cat}.")
        r = row(cat)
        if "enabled" in val:
            r.enabled = bool(val["enabled"])
        if "threshold" in val and eng.CATEGORIES[cat][1] is not None:
            try:
                t = parse_number(val["threshold"])
            except ValueError:
                raise Invalid(f"Limiar inválido em {eng.CATEGORIES[cat][4]}.")
            if not -100 <= t <= 1000:
                raise Invalid(f"Limiar fora da faixa em {eng.CATEGORIES[cat][4]}.")
            r.threshold = t
        if "severity" in val:
            if val["severity"] not in SEVERITIES:
                raise Invalid("Prioridade inválida.")
            r.severity = val["severity"]
        if "cooldown_hours" in val:
            try:
                c = int(val["cooldown_hours"])
            except (TypeError, ValueError):
                raise Invalid("Cooldown inválido.")
            if not 0 <= c <= 24 * 90:
                raise Invalid("Cooldown deve ficar entre 0 e 2160 horas.")
            r.cooldown_hours = c
    s.flush()
    s.commit()
    return config(workspace_id)


def _fingerprint(workspace_id: int) -> str:
    """Dados, regras e metas: se um deles mudar, a próxima consulta reavalia sem esperar os 15 minutos, mesmo
    que a mudança tenha chegado durante uma avaliação."""
    goals = [(g.platform, g.metric, g.value) for g in GoalRepository.list(workspace_id)]
    raw = repr((ModelResultRepository.fingerprint(workspace_id), config(workspace_id), goals))
    return hashlib.sha256(raw.encode()).hexdigest()


# --------------------------------------------------------------------------- avaliação

def _negative_anomalies(workspace_id: int, spec: FilterSpec, frame, window_days: int) -> dict:
    """Anomalias negativas recentes da conta, das plataformas e das campanhas.

    A falha de uma campanha só (pixel quebrado) some no total da plataforma, por isso o detector roda também por
    campanha. A da plataforma sai quando uma campanha dela explica a mesma métrica no mesmo período."""
    from services import ml_service
    from services.segments import add_campaign_key
    last_day = frame["date"].max()
    # Pela plataforma dos dados, não pelo nome: sem nome, a campanha é "Google Ads / Search / ...".
    platform_of = add_campaign_key(frame)[0].groupby("campaign")["platform"].first()

    def negatives(by):
        res = ml_service.anomalies(workspace_id, spec, by=by)
        if res.get("skipped"):
            log.info("Anomalias por campanha no workspace %s: avaliadas as %s de maior investimento; %s ficaram de fora",
                     workspace_id, ml_service.MAX_ANOMALY_CAMPAIGNS, res["skipped"])
        return [a for a in res.get("alerts", []) if a["is_negative"]] if res.get("status") == "ok" else []

    # "Recente" conta do último dia dos dados, não da última anomalia: sem isso, uma anomalia de
    # meses atrás continuaria aberta só por ser a mais nova.
    since = lambda days: (last_day - timedelta(days=days)).date().isoformat()
    camp = [{**a, "entity_type": "campaign"} for a in negatives("campaign") if a["scope"] != "Total da conta"]
    recent = [a for a in camp if a["period"]["end"] >= since(14)]
    explained = lambda w: any(a["metric"] == w["metric"] and a["period"] == w["period"]
                              and platform_of.get(a["scope"]) == w["scope"] for a in recent)
    recent += [w for w in negatives("platform") if w["period"]["end"] >= since(14) and not explained(w)]
    recent.sort(key=lambda a: (a.get("tracking") is None, -abs(a["z"] or 0)))
    return {"anomalies": recent[:10],
            # falha de medição dentro da janela avaliada: contamina os outros alertas da mesma campanha
            "tracking": {a["scope"]: a["period"]["label"] for a in camp if a.get("tracking") and a["period"]["end"] >= since(window_days - 1)}}


def _extras(workspace_id: int, cfg: dict, frame) -> dict:
    """Entradas de outros módulos: metas, anomalias recentes, previsão de 30 dias e redistribuição."""
    from services import goals_service, ml_service, recommendation_service
    spec = FilterSpec()
    out = {}
    try:
        gs = goals_service.status(workspace_id)
        out["goals"] = gs.get("items", [])
        out["goals_period"] = (gs.get("period") or {}).get("label")
    except Exception:
        log.exception("Metas indisponíveis para alertas")
    try:
        out.update(_negative_anomalies(workspace_id, spec, frame, int(cfg.get("window_days", 30))))
    except Exception:
        log.exception("Anomalias indisponíveis para alertas")
    if cfg.get("fatigue", {}).get("enabled", True):
        try:
            from machine_learning.trend_detection import by_scope
            out["fatigue"] = by_scope(ml_service.fatigue(workspace_id, spec).get("items", []))
        except Exception:
            log.exception("Desgaste indisponível para alertas")
    if cfg.get("future_risk", {}).get("enabled", True):
        try:
            out["forecast"] = ml_service.forecast_daily(workspace_id, spec, 30)
        except Exception:
            log.exception("Previsão indisponível para alertas")
    if cfg.get("budget_reallocation", {}).get("enabled", True):
        try:
            recs = recommendation_service.insights(workspace_id, spec).get("recommendations", [])
            out["reallocation"] = [r for r in recs if r.get("id") in ("budget_plan", "pause_to_scale", "platform_shift")]
        except Exception:
            log.exception("Recomendações indisponíveis para alertas")
    return out


def refresh(workspace_id: int, force: bool = False) -> dict:
    """Reavalia se os dados mudaram, se passou o intervalo ou se forçado. Devolve um resumo.

    Duas requisições ao mesmo tempo (o sino e a página, por exemplo) não avaliam em dobro: uma
    trava por workspace serializa a avaliação e a segunda reaproveita o resultado da primeira.
    No PostgreSQL, uma trava consultiva cobre também vários processos."""
    lock = _lock_for(workspace_id)
    if not lock.acquire(timeout=120):
        return {"ran": False, "busy": True, "ran_at": _now().isoformat()}
    started = _now()
    try:
        return _refresh_locked(workspace_id, force, started)
    finally:
        lock.release()


def _refresh_locked(workspace_id: int, force: bool, started) -> dict:
    s = get_session()
    if s.get_bind().dialect.name == "postgresql":
        from sqlalchemy import text
        s.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": 7_000_000 + workspace_id})
    fp = _fingerprint(workspace_id)
    run = s.scalar(select(AlertRun).where(AlertRun.workspace_id == workspace_id))
    if run and run.data_fingerprint == fp and (
            (not force and _now() - _aware(run.ran_at) < STALE_AFTER) or _aware(run.ran_at) >= started):
        s.commit()                                     # outra requisição acabou de avaliar
        return {"ran": False, "ran_at": _aware(run.ran_at).isoformat(), "created": 0, "updated": 0, "auto_resolved": 0}
    cfg = config(workspace_id)
    ctx = load_context(workspace_id, FilterSpec())
    findings, period = eng.evaluate(ctx["frame"], cfg, ctx["currency"], _extras(workspace_id, cfg, ctx["frame"]) if not ctx["frame"].empty else {})
    created, updated, new_alerts = 0, 0, []
    now = _now()
    seen = set()
    for f in findings:
        if f.fingerprint in seen:
            continue
        seen.add(f.fingerprint)
        open_alert = s.scalar(select(Alert).where(Alert.workspace_id == workspace_id, Alert.fingerprint == f.fingerprint,
                                                  Alert.status == "open"))
        if open_alert:
            _fill(open_alert, f, period, ctx["currency"])
            open_alert.last_seen_at = now
            open_alert.occurrences += 1
            updated += 1
            continue
        last_resolved = s.scalar(select(Alert).where(Alert.workspace_id == workspace_id, Alert.fingerprint == f.fingerprint,
                                                     Alert.status == "resolved", Alert.resolution == "manual")
                                 .order_by(Alert.resolved_at.desc()).limit(1))
        cooldown = timedelta(hours=cfg[f.category]["cooldown_hours"])
        if last_resolved and now - _aware(last_resolved.resolved_at) < cooldown:
            continue                                     # resolvido há pouco: respeita o cooldown
        a = Alert(workspace_id=workspace_id, fingerprint=f.fingerprint, category=f.category, kind=f.kind,
                  first_seen_at=now, last_seen_at=now)
        _fill(a, f, period, ctx["currency"])
        s.add(a)
        new_alerts.append(a)
        created += 1
    # Condição deixou de existir: resolve automaticamente
    auto = 0
    for a in s.scalars(select(Alert).where(Alert.workspace_id == workspace_id, Alert.status == "open")):
        if a.fingerprint not in seen:
            a.status, a.resolution, a.resolved_at = "resolved", "auto", now
            auto += 1
    if run is None:
        run = AlertRun(workspace_id=workspace_id, data_fingerprint=fp)
        s.add(run)
    run.data_fingerprint, run.ran_at, run.created, run.updated, run.auto_resolved = fp, now, created, updated, auto
    s.commit()
    log.info("Alertas avaliados: %s novos, %s atualizados, %s resolvidos automaticamente", created, updated, auto,
             extra={"event": "alerts_refresh", "workspace_id": workspace_id})
    if new_alerts:
        try:
            from services import notification_service
            notification_service.on_new_alerts(workspace_id, new_alerts)
        except Exception:
            log.exception("Falha ao notificar alertas novos")
    return {"ran": True, "ran_at": now.isoformat(), "created": created, "updated": updated, "auto_resolved": auto}


def _fill(a: Alert, f: eng.Finding, period: dict, currency: str) -> None:
    a.title, a.entity_type, a.entity, a.metric = f.title[:200], f.entity_type, f.entity[:255], f.metric
    # clean: o PostgreSQL recusa tipos do NumPy (np.float64), que o SQLite aceita
    a.current_value, a.reference_value, a.reference_label = metrics.clean(f.current), metrics.clean(f.reference), f.reference_label
    a.impact, a.impact_text, a.currency = metrics.clean(f.impact), f.impact_text, currency
    a.priority, a.confidence, a.recommendation, a.evidence = f.priority, f.confidence, f.recommendation, f.evidence
    a.period_start, a.period_end = period.get("start"), period.get("end")


# --------------------------------------------------------------------------- consulta e resolução

def to_dict(a: Alert) -> dict:
    return {"id": a.id, "category": a.category, "category_label": eng.CATEGORIES.get(a.category, ("", "", "", "", a.category))[4],
            "kind": a.kind, "title": a.title, "entity_type": a.entity_type, "entity": a.entity, "metric": a.metric,
            "current_value": a.current_value, "reference_value": a.reference_value, "reference_label": a.reference_label,
            "impact": a.impact, "impact_text": a.impact_text, "currency": a.currency, "priority": a.priority,
            "priority_label": eng.PRIORITY_LABEL.get(a.priority, a.priority), "confidence": a.confidence,
            "recommendation": a.recommendation, "evidence": a.evidence,
            "period": {"start": a.period_start.isoformat() if a.period_start else None,
                       "end": a.period_end.isoformat() if a.period_end else None},
            "status": a.status, "resolution": a.resolution, "occurrences": a.occurrences,
            "first_seen_at": _aware(a.first_seen_at).isoformat(), "last_seen_at": _aware(a.last_seen_at).isoformat(),
            "resolved_at": _aware(a.resolved_at).isoformat() if a.resolved_at else None}


def listing(workspace_id: int, status: str, kind: str | None, page: int, per_page: int) -> dict:
    s = get_session()
    q = select(Alert).where(Alert.workspace_id == workspace_id)
    if status in ("open", "resolved"):
        q = q.where(Alert.status == status)
    if kind:
        kinds = kind.split(",")
        if not set(kinds) <= {"problem", "risk", "opportunity"}:
            raise Invalid("Tipo inválido.")
        q = q.where(Alert.kind.in_(kinds))
    total = s.scalar(select(func.count()).select_from(q.subquery()))
    prio = {p: i for i, p in enumerate(reversed(SEVERITIES))}
    if status == "open":   # prioridade e impacto ordenados no banco, para valer entre páginas
        from sqlalchemy import case
        order = [case(prio, value=Alert.priority, else_=9), func.abs(func.coalesce(Alert.impact, 0)).desc(), Alert.id.desc()]
    else:
        order = [Alert.last_seen_at.desc()]
    items = list(s.scalars(q.order_by(*order).limit(per_page).offset((page - 1) * per_page)))
    counts = dict(s.execute(select(Alert.kind, func.count()).where(Alert.workspace_id == workspace_id, Alert.status == "open")
                            .group_by(Alert.kind)).all())
    return {"alerts": [to_dict(a) for a in items], "total": total,
            "open_counts": {k: counts.get(k, 0) for k in ("problem", "risk", "opportunity")}}


def resolve(workspace_id: int, alert_id: int, user_id: int, reopen: bool = False) -> dict:
    s = get_session()
    a = s.scalar(select(Alert).where(Alert.workspace_id == workspace_id, Alert.id == alert_id))
    if a is None:
        raise LookupError("Alerta não encontrado.")
    if reopen:
        if s.scalar(select(Alert).where(Alert.workspace_id == workspace_id, Alert.fingerprint == a.fingerprint,
                                        Alert.status == "open", Alert.id != a.id)):
            raise Invalid("Já existe um alerta aberto para esta mesma situação.")
        a.status, a.resolution, a.resolved_at, a.resolved_by = "open", None, None, None
    else:
        a.status, a.resolution, a.resolved_at, a.resolved_by = "resolved", "manual", _now(), user_id
    s.commit()
    return to_dict(a)
