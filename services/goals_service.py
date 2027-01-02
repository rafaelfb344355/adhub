"""Metas e orçamento do workspace.

Avaliadas no último mês completo dos dados (os arquivos importados costumam ser
históricos, então "este mês" quase nunca tem dados). Valores em dinheiro usam a moeda
principal do workspace; se os dados não estiverem nela (sem cotação), a meta fica
"sem comparação" em vez de comparar moedas diferentes.
"""
from __future__ import annotations

import calendar

from database.models import GOAL_METRICS
from database.repositories import GoalRepository
from services import metrics, platform_service
from services.currency import base_currency
from services.dashboard_service import load_context
from services.filters import FilterSpec
from services.numbers import parse_number

LABELS = {"roas_min": "ROAS mínimo", "cpa_max": "CPA máximo", "acos_max": "ACoS máximo", "budget_monthly": "Orçamento mensal",
          "roi_min": "ROI de mídia mínimo (%)", "cac_max": "CAC máximo"}
MONEY = {"cpa_max", "budget_monthly", "cac_max"}


class Invalid(ValueError):
    pass


def to_dict(g) -> dict:
    return {"id": g.id, "platform": g.platform, "metric": g.metric, "metric_label": LABELS[g.metric], "value": g.value}


def save(workspace_id: int, user_id: int, platform: str | None, metric: str, value) -> None:
    if metric not in GOAL_METRICS:
        raise Invalid("Tipo de meta inválido.")
    platform = (platform or "").strip() or None
    if platform and platform not in platform_service.known_names(workspace_id):
        raise Invalid("Plataforma desconhecida.")
    try:
        value = parse_number(value, money=metric in MONEY)
    except (ValueError, OverflowError):
        raise Invalid("Valor inválido.")
    if metric == "roi_min":
        if not -100 <= value <= 100000:
            raise Invalid("O ROI mínimo deve ficar entre -100% e 100.000%.")
    elif not value > 0 or (metric == "acos_max" and value > 1000):
        raise Invalid("O valor precisa ser maior que zero.")
    GoalRepository.upsert(workspace_id, platform, metric, value, user_id)


def _last_full_month(df):
    months = df["date"].dt.to_period("M")
    last = df["date"].max()
    end = last.to_period("M")
    if last.day < calendar.monthrange(last.year, last.month)[1] - 3 and (months < end).any():
        end -= 1                                # último mês incompleto: avalia o anterior
    return end, df[months == end]


def status(workspace_id: int) -> dict:
    goals = GoalRepository.list(workspace_id)
    base = base_currency(workspace_id)
    out = {"goals": [to_dict(g) for g in goals], "items": [], "breaches": 0, "base_currency": base, "period": None}
    if not goals:
        return out
    ctx = load_context(workspace_id, FilterSpec())
    df = ctx["frame"]
    if df.empty:
        out["message"] = "Importe dados para acompanhar as metas."
        return out
    month, mdf = _last_full_month(df)
    out["period"] = {"month": str(month), "label": f"{metrics.MONTHS_PT[month.month - 1]}/{month.year}"}
    same_currency = ctx["currency"] == base
    for g in goals:
        part = mdf if g.platform is None else mdf[mdf["platform"] == g.platform]
        item = {**to_dict(g), "scope": g.platform or "Todas as plataformas", "actual": None, "status": "no_data"}
        if g.metric in MONEY and not same_currency:
            item["reason"] = f"Os dados estão em {ctx['currency']} e a meta em {base}: cadastre a cotação."
        elif part.empty:
            item["reason"] = "Sem dados no mês avaliado."
        else:
            agg = metrics.aggregate(part)
            nc = part[part["new_customers"].notna()] if "new_customers" in part else part.iloc[0:0]
            cac = (nc["ad_spend"].sum() / nc["new_customers"].sum()) if len(nc) and nc["new_customers"].sum() > 0 else None
            roi = ((agg["revenue"] - agg["ad_spend"]) / agg["ad_spend"] * 100) if agg["revenue"] is not None and agg["ad_spend"] else None
            actual = {"roas_min": agg["roas"], "cpa_max": agg["cpa"], "acos_max": agg["acos"],
                      "budget_monthly": agg["ad_spend"], "roi_min": roi, "cac_max": cac}[g.metric]
            item["actual"] = actual
            if actual is None:
                item["reason"] = "A métrica não está disponível nos dados (faltam receita ou conversões)."
            else:
                ok = actual >= g.value if g.metric in ("roas_min", "roi_min") else actual <= g.value
                item["status"] = "ok" if ok else "breach"
                if g.metric == "budget_monthly":
                    item["used_pct"] = metrics.clean(actual / g.value * 100)
        out["items"].append(item)
    out["breaches"] = sum(1 for i in out["items"] if i["status"] == "breach")
    out["currency"] = ctx["currency"]
    return out
