"""Notificações por e-mail: preferências por usuário e workspace, envio imediato de alertas novos
e resumos periódicos (diário, semanal, mensal).

Categorias:
- critical_alerts: problemas e riscos de prioridade alta ou crítica;
- losses: receita abaixo do investimento, investimento sem conversões, gasto alto com retorno
  baixo e risco de ROAS < 1;
- opportunities: oportunidades identificadas;
- drops: quedas de receita/conversões, desempenho abaixo da média e anomalias;
- periodic_report: indicadores do período; financial_summary: rentabilidade;
- forecasts: previsão de receita e investimento dos próximos 30 dias.

Alertas podem ser imediatos ou agrupados por frequência; relatórios, só por frequência.
Os resumos periódicos saem pelo comando `flask notifications-send` (agendar a cada hora: ele
envia só o que estiver vencido para cada pessoa).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from html import escape

from flask import g
from sqlalchemy import select

from database.connection import get_session
from database.models import NOTIFY_CATEGORIES, NOTIFY_FREQUENCIES, Alert, NotificationSetting, User, Workspace, WorkspaceMember
from machine_learning.common import plural
from services import email_service

log = logging.getLogger("adhub.notifications")
LABELS = {"critical_alerts": "Alertas críticos", "losses": "Identificação de prejuízos", "opportunities": "Oportunidades de crescimento",
          "drops": "Quedas significativas de desempenho", "periodic_report": "Relatório periódico", "financial_summary": "Resumo financeiro",
          "forecasts": "Previsões de receita e investimento"}
ALERT_CATEGORIES = ("critical_alerts", "losses", "opportunities", "drops")
REPORT_CATEGORIES = ("periodic_report", "financial_summary", "forecasts")
DEFAULTS = {"critical_alerts": (True, "immediate")}          # o resto começa desligado (só com opt-in)
PERIOD = {"daily": timedelta(days=1), "weekly": timedelta(days=7), "monthly": timedelta(days=30)}
LOSS = {"media_loss", "spend_no_results", "high_spend_low_return"}
DROPS = {"revenue_drop", "conversions_drop", "below_history", "anomaly"}


class Invalid(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc)


def _aware(dt):
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def matches(category: str, a: Alert) -> bool:
    if category == "critical_alerts":
        return a.kind in ("problem", "risk") and a.priority in ("high", "critical")
    if category == "losses":
        return a.category in LOSS or (a.category == "future_risk" and a.metric == "roas")
    if category == "opportunities":
        return a.kind == "opportunity"
    if category == "drops":
        return a.category in DROPS
    return False


# --------------------------------------------------------------------------- preferências

def settings(workspace_id: int, user_id: int) -> list[dict]:
    rows = {r.category: r for r in get_session().scalars(select(NotificationSetting).where(
        NotificationSetting.workspace_id == workspace_id, NotificationSetting.user_id == user_id))}
    out = []
    for cat in NOTIFY_CATEGORIES:
        r = rows.get(cat)
        enabled, freq = (r.enabled, r.frequency) if r else DEFAULTS.get(cat, (False, "daily" if cat in ALERT_CATEGORIES else "weekly"))
        out.append({"category": cat, "label": LABELS[cat], "enabled": enabled, "frequency": freq,
                    "allows_immediate": cat in ALERT_CATEGORIES,
                    "last_sent_at": _aware(r.last_sent_at).isoformat() if r and r.last_sent_at else None})
    return out


def save_settings(workspace_id: int, user_id: int, items: list) -> list[dict]:
    if not isinstance(items, list):
        raise Invalid("Formato inválido.")
    s = get_session()
    rows = {r.category: r for r in s.scalars(select(NotificationSetting).where(
        NotificationSetting.workspace_id == workspace_id, NotificationSetting.user_id == user_id))}
    for it in items:
        cat, freq = (it or {}).get("category"), (it or {}).get("frequency")
        if cat not in NOTIFY_CATEGORIES:
            raise Invalid(f"Categoria inválida: {cat}.")
        if freq not in NOTIFY_FREQUENCIES:
            raise Invalid("Frequência inválida.")
        if freq == "immediate" and cat not in ALERT_CATEGORIES:
            raise Invalid(f"{LABELS[cat]} só pode ser diário, semanal ou mensal.")
        r = rows.get(cat)
        if r is None:
            r = NotificationSetting(workspace_id=workspace_id, user_id=user_id, category=cat)
            s.add(r)
            rows[cat] = r
        r.enabled, r.frequency = bool(it.get("enabled")), freq
    s.commit()
    return settings(workspace_id, user_id)


def _recipients(workspace_id: int, category: str, frequency: str | None = None) -> list[tuple[User, NotificationSetting | None]]:
    """Membros do workspace com a categoria ligada (preferência salva ou padrão)."""
    s = get_session()
    members = s.execute(select(User).join(WorkspaceMember, WorkspaceMember.user_id == User.id)
                        .where(WorkspaceMember.workspace_id == workspace_id, User.is_active.is_(True))).scalars().all()
    rows = {r.user_id: r for r in s.scalars(select(NotificationSetting).where(
        NotificationSetting.workspace_id == workspace_id, NotificationSetting.category == category))}
    out = []
    for u in members:
        r = rows.get(u.id)
        enabled, freq = (r.enabled, r.frequency) if r else DEFAULTS.get(category, (False, None))
        if enabled and (frequency is None or freq == frequency) and u.email_verified_at:
            out.append((u, r))
    return out


# --------------------------------------------------------------------------- conteúdo

def _money(v, cur):
    if v is None:
        return "—"
    return f"{cur} " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _alerts_html(alerts: list[Alert]) -> tuple[str, str]:
    kind = {"problem": "Problema", "risk": "Risco (projeção)", "opportunity": "Oportunidade"}
    rows_html, rows_text = [], []
    for a in alerts:
        impact = _money(a.impact, a.currency or "") if a.impact is not None else "—"
        rows_html.append(
            f"<tr><td style='padding:10px;border-bottom:1px solid #E5E7EB;vertical-align:top'><strong>{escape(a.title)}</strong>"
            f"<div style='color:#6B7280;font-size:13px'>{kind.get(a.kind, a.kind)} · prioridade {escape(a.priority)} · {escape(a.entity)}</div>"
            f"<div style='font-size:13px;margin-top:6px'>{escape(a.evidence or '')}</div>"
            f"<div style='font-size:13px;margin-top:6px'><strong>Recomendação:</strong> {escape(a.recommendation)}</div></td>"
            f"<td style='padding:10px;border-bottom:1px solid #E5E7EB;text-align:right;white-space:nowrap;vertical-align:top'>{escape(impact)}"
            f"<div style='color:#6B7280;font-size:12px'>{escape(a.impact_text or '')}</div></td></tr>")
        rows_text.append(f"- {a.title} ({kind.get(a.kind)}, {a.entity})\n  Impacto estimado: {impact}\n  {a.evidence or ''}\n"
                         f"  Recomendação: {a.recommendation}")
    table = ("<table style='border-collapse:collapse;width:100%;font-size:14px'><tr><th style='text-align:left;padding:10px;"
             "border-bottom:2px solid #111827'>Alerta</th><th style='text-align:right;padding:10px;border-bottom:2px solid #111827'>"
             "Impacto estimado</th></tr>" + "".join(rows_html) + "</table>")
    return table, "\n".join(rows_text)


def _send_alerts(workspace: Workspace, user: User, alerts: list[Alert], kind: str) -> list:
    table, text_rows = _alerts_html(alerts)
    link = email_service.base_url() + "/alertas"
    total = plural(len(alerts), "alerta", "alertas")
    subject = f"[AdHub] {total} em {workspace.name}"
    text = (f"Olá, {user.name}.\n\n{total} no workspace {workspace.name}:\n\n{text_rows}\n\n"
            f"Ver no AdHub: {link}\n\nRiscos são projeções, não prejuízos confirmados. Impactos são estimativas.\n"
            "Para mudar o que você recebe: Configurações → Notificações por e-mail.")
    html = email_service._html([f"Olá, {escape(user.name)}.", f"<strong>{total}</strong> no workspace "
                                f"<strong>{escape(workspace.name)}</strong>:"], ("Abrir alertas", link),
                               "Riscos são projeções, não prejuízos confirmados. Impactos são estimativas. Para mudar o que você recebe: "
                               "Configurações → Notificações por e-mail.", extra_html=table)
    return email_service.send_many([user.email], subject, text, html, kind=kind, workspace_id=workspace.id,
                                   user_ids={user.email: user.id})


def on_new_alerts(workspace_id: int, alerts: list[Alert]) -> int:
    """Chamado pelo motor quando surgem alertas novos: envia na hora para quem pediu "imediatamente"."""
    s = get_session()
    ws = s.get(Workspace, workspace_id)
    sent = 0
    per_user: dict[int, tuple[User, set]] = {}
    for cat in ALERT_CATEGORIES:
        hits = [a for a in alerts if matches(cat, a)]
        if not hits:
            continue
        for user, _ in _recipients(workspace_id, cat, "immediate"):
            per_user.setdefault(user.id, (user, set()))[1].update(a.id for a in hits)
    by_id = {a.id: a for a in alerts}
    for user, ids in per_user.values():
        res = _send_alerts(ws, user, [by_id[i] for i in sorted(ids)], "alert")
        sent += sum(1 for r in res if r.status == "accepted")
    if per_user:
        for a in alerts:
            a.notified_at = _now()
        s.commit()
    return sent


# --------------------------------------------------------------------------- resumos periódicos

def _report_section(workspace_id: int, category: str) -> tuple[str, str] | None:
    from services import dashboard_service, finance_service, ml_service
    from services.filters import FilterSpec
    spec = FilterSpec()
    if category == "periodic_report":
        ov = dashboard_service.overview(workspace_id, spec)
        if ov.get("empty"):
            return None
        k, cur = ov["kpis"], ov["meta"]["currency"]
        items = [("Investimento", _money(k["ad_spend"], cur)), ("Receita", _money(k["revenue"], cur)),
                 ("ROAS", f"{k['roas']:.2f}x" if k.get("roas") else "—"), ("CPA", _money(k.get("cpa"), cur)),
                 ("Conversões", f"{k.get('conversions') or 0:,.0f}".replace(",", "."))]
        title = "Indicadores (todo o histórico do workspace)"
    elif category == "financial_summary":
        fs = finance_service.summary(workspace_id, spec)
        c, cur = fs["current"], fs["meta"]["currency"]
        if c.get("revenue") is None:
            return None
        covered = c.get("coverage", {}).get("gross_revenue_pct") or 0
        items = [("Receita", _money(c["revenue"], cur)), ("Investimento em mídia", _money(c["ad_spend"], cur)),
                 ("Resultado sobre a mídia (não é lucro)", _money(c["media_result"], cur)),
                 ("ROI de mídia", f"{c['media_roi_pct']:.1f}%" if c.get("media_roi_pct") is not None else "—"),
                 ("Lucro bruto" + (f" (só {covered:.0f}% da receita tem custo dos produtos)" if 0 < covered < 99.5 else ""),
                  _money(c.get("gross_profit"), cur) if c.get("gross_profit") is not None else "sem custos nos dados")]
        title = f"Resumo financeiro ({(c.get('period') or {}).get('label', 'período')})"
    else:
        fc = ml_service.forecast_daily(workspace_id, spec, 30)
        if fc.get("status") != "ok":
            return None
        cur = fc.get("currency") or ""
        t = fc["targets"]
        items = []
        for key, label in (("revenue", "Receita prevista (30 dias)"), ("ad_spend", "Investimento previsto (30 dias)")):
            v = t.get(key, {})
            if v.get("status") == "ok":
                items.append((label, f"{_money(v['total'], cur)} (faixa 80%: {_money(v['low'], cur)} a {_money(v['high'], cur)})"))
        title = "Previsão para os próximos 30 dias (estimativa, não garantia)"
    html = (f"<h3 style='margin:18px 0 8px;font-size:15px'>{escape(title)}</h3><table style='border-collapse:collapse;width:100%;font-size:14px'>"
            + "".join(f"<tr><td style='padding:6px 8px;border-bottom:1px solid #E5E7EB'>{escape(l)}</td>"
                      f"<td style='padding:6px 8px;border-bottom:1px solid #E5E7EB;text-align:right'>{escape(v)}</td></tr>" for l, v in items)
            + "</table>")
    text = title + "\n" + "\n".join(f"- {l}: {v}" for l, v in items)
    return html, text


def run_digests(now: datetime | None = None) -> dict:
    """Envia os resumos vencidos de todos os workspaces. Seguro para rodar a cada hora."""
    s = get_session()
    now = now or _now()
    stats = {"emails": 0, "accepted": 0, "failed": 0}
    for ws in s.scalars(select(Workspace).order_by(Workspace.id)):
        g.rls_user_id = ws.owner_id                       # RLS: lê os dados como o dono do workspace
        from database.rls import refresh as _rls_refresh
        _rls_refresh(s)
        due: dict[int, dict] = {}
        for cat in NOTIFY_CATEGORIES:
            for freq in ("daily", "weekly", "monthly"):
                for user, row in _recipients(ws.id, cat, freq):
                    last = _aware(row.last_sent_at) if row else None
                    if last and now - last < PERIOD[freq] - timedelta(minutes=5):
                        continue
                    due.setdefault(user.id, {"user": user, "cats": []})["cats"].append((cat, row, last))
        for info in due.values():
            user = info["user"]
            html_parts, text_parts = [], []
            for cat, row, last in info["cats"]:
                if cat in ALERT_CATEGORIES:
                    since = last or (now - timedelta(days=30))
                    alerts = [a for a in s.scalars(select(Alert).where(Alert.workspace_id == ws.id, Alert.status == "open",
                                                                         Alert.first_seen_at >= since)) if matches(cat, a)]
                    if alerts:
                        t_html, t_text = _alerts_html(alerts)
                        html_parts.append(f"<h3 style='margin:18px 0 8px;font-size:15px'>{escape(LABELS[cat])}</h3>{t_html}")
                        text_parts.append(f"{LABELS[cat]}\n{t_text}")
                else:
                    try:
                        sec = _report_section(ws.id, cat)
                    except Exception:
                        log.exception("Seção %s indisponível", cat)
                        sec = None
                    if sec:
                        html_parts.append(sec[0])
                        text_parts.append(sec[1])
            if not html_parts:
                continue
            link = email_service.base_url() + "/dashboard" if _has_request() else "/dashboard"
            subject = f"[AdHub] Resumo de {ws.name}"
            text = f"Olá, {user.name}.\n\nResumo do workspace {ws.name}:\n\n" + "\n\n".join(text_parts)
            html = email_service._html([f"Olá, {escape(user.name)}.", f"Resumo do workspace <strong>{escape(ws.name)}</strong>:"],
                                       None, "Para mudar o que você recebe: Configurações → Notificações por e-mail.",
                                       extra_html="".join(html_parts))
            res = email_service.send_many([user.email], subject, text, html, kind="digest", workspace_id=ws.id,
                                          user_ids={user.email: user.id})
            stats["emails"] += len(res)
            stats["accepted"] += sum(1 for r in res if r.status in ("accepted", "logged"))
            stats["failed"] += sum(1 for r in res if r.status == "failed")
            if any(r.ok for r in res):
                for cat, row, _ in info["cats"]:
                    if row is None:
                        row = NotificationSetting(workspace_id=ws.id, user_id=user.id, category=cat, enabled=True,
                                                  frequency=DEFAULTS.get(cat, (True, "daily"))[1])
                        s.add(row)
                    row.last_sent_at = now
                s.commit()
    g.pop("rls_user_id", None)
    return stats


def _has_request() -> bool:
    from flask import has_request_context
    return has_request_context()


def send_test(user: User, workspace_id: int) -> dict:
    link = email_service.base_url() + "/configuracoes#notificacoes"
    text = (f"Olá, {user.name}.\n\nEste é um e-mail de teste do AdHub. Se você recebeu, o envio está funcionando.\n\n{link}")
    html = email_service._html([f"Olá, {escape(user.name)}.", "Este é um e-mail de teste do AdHub. Se você recebeu, o envio está funcionando."],
                               ("Abrir configurações", link), "Você recebeu porque pediu um envio de teste.")
    r = email_service.send_many([user.email], "[AdHub] E-mail de teste", text, html, kind="test", workspace_id=workspace_id,
                                user_ids={user.email: user.id})[0]
    return r.to_dict()
