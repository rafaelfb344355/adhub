"""Recomendações priorizadas a partir dos modelos (determinístico, auditável).

Cada recomendação traz: problema ou oportunidade, motivo com os números,
ação prática, indicador relacionado e impacto estimado. O impacto vem do recomendador
de verba (com faixa de incerteza) ou, sem histórico para ele, de uma conta simples e
declarada (realocar X% supondo que o ROAS se mantém); nunca é um número sem origem. A ordem é pelo impacto em dinheiro.

Na Fase 5 o agente de IA (LLM) passa a redigir as explicações a partir destes
mesmos objetos; os números continuam vindo daqui.
"""
from __future__ import annotations

from datetime import date, timedelta
from urllib.parse import quote

from machine_learning import trend_detection
from machine_learning.classification import MIN_DAYS
from machine_learning.common import plural, pt
from services import metrics, ml_service
from services.dashboard_service import load_context
from services.details_service import ranking
from services.filters import FilterSpec

REALLOC_FROM_PAUSE = 0.20
REALLOC_PLATFORM = 0.10
RECENT_DAYS = 28          # anomalia mais antiga que isso não é recomendação de agora


def _money(v, cur):
    return f"{metrics.symbol(cur)} {pt(v, 0)}" if v is not None else "—"


def _money2(v, cur):
    return f"{metrics.symbol(cur)} {pt(v, 2)}"


def _pause_to_scale(cls: dict, cur: str) -> dict | None:
    s = {x["class"]: x for x in cls.get("summary", [])}
    pause, scale = s.get("Pausar"), s.get("Escalar")
    if not pause or not scale or not pause["count"] or not scale["count"] or pause["roas"] is None:
        return None
    moved = pause["ad_spend"] * REALLOC_FROM_PAUSE
    impact = moved * (scale["roas"] - pause["roas"])
    if impact <= 0:
        return None
    best = "A campanha classificada como Escalar tem" if scale["count"] == 1 else f"As {scale['count']} campanhas classificadas como Escalar têm"
    return {
        "id": "pause_to_scale", "kind": "oportunidade", "severity": "alta",
        "title": "Realocar verba das campanhas de pior retorno",
        "problem": (f"{plural(pause['count'], 'campanha classificada como Pausar consome', 'campanhas classificadas como Pausar consomem')} {_money(pause['ad_spend'], cur)} "
                    f"com ROAS de {pt(pause['roas'], 2)}x."),
        "reason": (f"{best} ROAS de {pt(scale['roas'], 2)}x, "
                   f"{pt(scale['roas'] / pause['roas'], 1)} vezes maior, com CPA abaixo da mediana da conta."),
        "action": (f"Reduza a verba das campanhas em Pausar e teste realocar {pt(REALLOC_FROM_PAUSE * 100, 0)}% "
                   f"({_money(moved, cur)}) nas campanhas para Escalar, acompanhando o ROAS semana a semana."),
        "indicator": {"label": "ROAS Pausar vs. Escalar", "value": f"{pt(pause['roas'], 2)}x → {pt(scale['roas'], 2)}x"},
        "impact": {"value": impact, "text": f"até {_money(impact, cur)} de receita adicional"},
        "caveat": "Estimativa simples: supõe que as campanhas para Escalar mantêm o ROAS com mais verba, o que nem sempre acontece.",
        "link": "/detalhamento#segmentacao",
    }


def _budget_plan(plan: dict, cur: str) -> dict | None:
    """Recomendação principal: mesma verba total, redistribuída pelo retorno marginal (machine_learning/budget_optimizer.py)."""
    if plan.get("status") != "ok":
        return None
    up = [r for r in plan["rows"] if r["change_pct"] >= 2]
    down = [r for r in reversed(plan["rows"]) if r["change_pct"] <= -2]
    if not up or not down:
        return None
    up.sort(key=lambda r: r["spend"] - r["suggested"])            # maior movimento em dinheiro primeiro
    down.sort(key=lambda r: r["suggested"] - r["spend"])
    what = "margem" if plan["basis"] == "margem" else "receita"
    change = lambda r: f"{r['campaign']} ({'+' if r['change_pct'] > 0 else ''}{pt(r['change_pct'], 0)}%)"
    best, worst = max(up, key=lambda r: r["marginal_return"]), min(down, key=lambda r: r["marginal_return"])
    return {
        "id": "budget_plan", "kind": "oportunidade", "severity": "alta",
        "title": "Redistribuir a verba entre as campanhas",
        "problem": (f"Nos últimos {plan['days']} dias, o próximo {metrics.symbol(cur)} 1 em {worst['campaign']} traria {_money2(worst['marginal_return'], cur)} "
                    f"de {what}; em {best['campaign']}, {_money2(best['marginal_return'], cur)}."),
        "reason": ("O modelo estima quanto cada campanha ainda responde a mais verba, descontando a sazonalidade, "
                   "em vez de supor que o ROAS médio se mantém."),
        "action": (f"Mova {_money(plan['moved'], cur)} sem mudar o total. Aumente {', '.join(change(r) for r in up[:3])}; "
                   f"reduza {', '.join(change(r) for r in down[:3])}. Reavalie em duas semanas."),
        "indicator": {"label": f"Ganho estimado, em relação à {what} de {plan['days']} dias", "value": f"+{pt(plan['gain_pct'], 0)}%"},
        "impact": {"value": plan["gain"], "text": (f"cerca de {_money(plan['gain'], cur)} de {what} a mais em {plan['days']} dias "
                                                    f"(faixa de 80%: {_money(plan['gain_low'], cur)} a {_money(plan['gain_high'], cur)})")},
        "caveat": ("Estimativa a partir do histórico, não de um experimento: supõe que as condições recentes se mantêm e usa a "
                   "atribuição de cada plataforma. Em 100 lojas simuladas, o ganho médio de margem foi de 6,6%; em conta real "
                   "ainda não foi testado. Mude aos poucos."),
        "link": "/dashboard#plano",
    }


def _fatigue(result: dict, cur: str) -> list[dict]:
    out = []
    for i in trend_detection.by_scope(result.get("items", []))[:2]:
        out.append({
            "id": "fatigue", "kind": "alerta", "severity": "alta",
            "title": f"{i['scope']} vem perdendo força",
            "problem": trend_detection.describe(i),
            "reason": f"Piora sustentada, além da variação das outras campanhas. Causa provável: {i['cause']}.",
            "action": i["action"],
            "indicator": {"label": i["metric_label"], "value": f"{'+' if i['change_pct'] > 0 else ''}{pt(i['change_pct'], 0)}%"},
            "impact": {"value": None, "text": "Impacto não estimado"},
            "caveat": None, "link": "/alertas", "scope": i["scope"],
        })
    return out


def _platform_shift(by_platform: list, cur: str) -> dict | None:
    rows = [r for r in by_platform if r["roas"] is not None and r["ad_spend"]]
    if len(rows) < 2:
        return None
    best = max(rows, key=lambda r: r["roas"])
    worst = min(rows, key=lambda r: r["roas"])
    if best["platform"] == worst["platform"] or best["roas"] <= worst["roas"] * 1.15:
        return None
    moved = worst["ad_spend"] * REALLOC_PLATFORM
    impact = moved * (best["roas"] - worst["roas"])
    return {
        "id": "platform_shift", "kind": "oportunidade", "severity": "média",
        "title": f"Testar mais verba em {best['platform']}",
        "problem": (f"{worst['platform']} recebe {pt(worst['spend_share'], 0)}% do investimento com ROAS de "
                    f"{pt(worst['roas'], 2)}x."),
        "reason": f"{best['platform']} entrega ROAS de {pt(best['roas'], 2)}x com {pt(best['spend_share'], 0)}% da verba.",
        "action": (f"Mova {pt(REALLOC_PLATFORM * 100, 0)}% da verba de {worst['platform']} ({_money(moved, cur)}) para "
                   f"{best['platform']} como teste e compare o resultado depois de duas semanas."),
        "indicator": {"label": "ROAS por plataforma", "value": f"{pt(worst['roas'], 2)}x → {pt(best['roas'], 2)}x"},
        "impact": {"value": impact, "text": f"até {_money(impact, cur)} de receita adicional"},
        "caveat": "Cada plataforma conta vendas por um modelo e um prazo próprios; parte da diferença de ROAS pode vir daí.",
        "link": f"/comparativo?a={quote(best['platform'])}&b={quote(worst['platform'])}",
    }


def _recent_anomalies(anom: dict, cur: str, last_day: date) -> list[dict]:
    if anom.get("status") != "ok":
        return []
    cutoff = (last_day - timedelta(days=RECENT_DAYS)).isoformat()
    negatives = [a for a in anom["alerts"] if a["is_negative"] and a["period"]["end"] >= cutoff]
    if not negatives:
        return []
    out = []
    for a in sorted(negatives, key=lambda a: (a["period"]["start"], abs(a["z"])), reverse=True)[:1]:
        val = (f"{pt(a['value'], 2)}x" if a["metric"] == "roas" else f"{pt(a['value'], 2)}%" if a["metric"] == "ctr"
               else _money(a["value"], cur))
        exp = (f"{pt(a['expected'], 2)}x" if a["metric"] == "roas" else f"{pt(a['expected'], 2)}%" if a["metric"] == "ctr"
               else _money(a["expected"], cur))
        out.append({
            "id": "anomaly", "kind": "alerta", "severity": a["severity"],
            "title": f"{a['metric_label']} em {a['kind']} em {a['scope']}",
            "problem": f"{a['metric_label']} de {val} na {a['period']['label']}, contra {exp} esperados ({pt(a['change_pct'], 0)}%).",
            "reason": "O valor ficou fora da faixa normal dos períodos anteriores (detecção de anomalias).",
            "action": a["action"],
            "indicator": {"label": a["metric_label"], "value": val},
            "impact": {"value": abs(a["impact"]) if a["impact"] is not None else None,
                       "text": (f"{_money(abs(a['impact']), cur)} de {a['impact_text']}" if a["impact"] is not None
                                else a["impact_text"])},
            "caveat": None, "link": "/#alertas", "period": a["period"],
        })
    return out


def _seasonal_peaks(anom: dict) -> list[dict]:
    """Altas de receita ou investimento em datas fortes do varejo, uma linha por data, da mais recente para a mais antiga."""
    events: dict[str, dict] = {}
    for a in anom.get("alerts", []):                     # já vêm da mais recente para a mais antiga
        if a.get("calendar_event"):
            e = events.setdefault(a["calendar_event"], {"event": a["calendar_event"], "count": 0, "label": a["period"]["label"]})
            e["count"] += 1
    return list(events.values())


def _ctr_fatigue(cls: dict, cur: str) -> dict | None:
    rows = [r for r in cls.get("rows", []) if r["class"] == "Otimizar" and any("CTR" in f for f in r["factors"])]
    if len(rows) < 3:
        return None
    spend = sum(r["ad_spend"] or 0 for r in rows)
    return {
        "id": "ctr_low", "kind": "oportunidade", "severity": "média",
        "title": "Renovar criativos de campanhas com CTR baixo",
        "problem": f"{len(rows)} campanhas estão entre os 25% menores CTR da conta.",
        "reason": "CTR baixo encarece o clique e reduz o volume de conversões com a mesma verba.",
        "action": "Teste novos criativos e chamadas nessas campanhas, começando pelas de maior investimento.",
        "indicator": {"label": "Campanhas com CTR baixo", "value": str(len(rows))},
        "impact": {"value": None, "text": f"{_money(spend, cur)} de investimento nessas campanhas"},
        "caveat": None, "link": "/detalhamento#segmentacao",
    }


def _forecast_drop(fc: dict, cur: str) -> dict | None:
    s = (fc.get("series") or {}).get("revenue") or {}
    if s.get("status") != "ok" or s.get("trend") != "queda":
        return None
    ch = s["change_vs_last3_pct"]
    lost = sum(p["value"] for p in s["points"]) * (-ch / 100) / (1 + ch / 100) if ch else None
    return {
        "id": "forecast_drop", "kind": "alerta", "severity": "média",
        "title": "Receita projetada em queda",
        "problem": f"A previsão indica receita {pt(abs(ch), 1)}% abaixo da média dos últimos 3 meses.",
        "reason": f"Modelo de {s['model']} ajustado ao histórico mensal.",
        "action": "Revise as campanhas para Escalar e antecipe testes de criativos antes da queda se confirmar.",
        "indicator": {"label": "Receita prevista (3 meses)", "value": _money(sum(p["value"] for p in s["points"]), cur)},
        "impact": {"value": lost, "text": f"cerca de {_money(lost, cur)} a menos nos próximos 3 meses" if lost else ""},
        "caveat": "Previsões com pouco histórico têm intervalo de confiança largo.", "link": "/#previsao",
    }


def insights(workspace_id: int, spec: FilterSpec) -> dict:
    ctx = load_context(workspace_id, spec)
    df = ctx["frame"]
    cur = ctx["currency"]
    meta = {"currency": cur, "currency_assumed": ctx["currency_assumed"], "is_demo": ctx["is_demo"]}
    if df.empty:
        return {"status": "empty", "meta": meta, "recommendations": []}

    cls = ml_service.classify(workspace_id, spec)
    anom = ml_service.anomalies(workspace_id, spec)
    fc = ml_service.forecast(workspace_id, spec)
    plan = ml_service.budget_plan(workspace_id, spec)
    worn = ml_service.fatigue(workspace_id, spec)

    # Com histórico suficiente vale o plano de verba. As contas simples abaixo supõem ROAS constante e
    # só entram quando o modelo não pode ser estimado; nunca as duas coisas, que poderiam se contradizer.
    if plan["status"] in ("ok", "no_change"):
        budget = [_budget_plan(plan, cur)]
    elif (spec.days() or MIN_DAYS) < MIN_DAYS:           # um dia de vendas não justifica mover verba
        budget = []
    else:
        budget = [_pause_to_scale(cls, cur), _platform_shift(metrics.group(df, "platform"), cur)]
    candidates = [*budget, _forecast_drop(fc, cur), *_recent_anomalies(anom, cur, df["date"].max().date()),
                  *_fatigue(worn, cur), _ctr_fatigue(cls, cur)]
    recs = [c for c in candidates if c]
    sev = {"alta": 0, "média": 1, "baixa": 2}
    recs.sort(key=lambda r: (r["impact"]["value"] is None, -(r["impact"]["value"] or 0), sev.get(r["severity"], 3)))

    rk = ranking(df)
    negative_alerts = [a for a in anom.get("alerts", []) if a["is_negative"]][:6] if anom.get("status") == "ok" else []
    return {
        "status": "ok", "meta": meta,
        "source": "Modelos do AdHub (verba, desgaste, classificação, anomalias e previsão) aplicados aos seus dados",
        "top": recs[0] if recs else None,
        "recommendations": recs,
        "budget_plan": plan, "fatigue": worn.get("items", []),
        "best_campaigns": rk.get("best", [])[:3],
        "worst_campaigns": rk.get("worst", [])[:3],
        # preenchida quando as campanhas não puderam ser comparadas: "nenhuma vai mal" seria falso
        "classification_message": cls.get("message"),
        "ranking_rule": rk.get("rule"), "ranking_min_spend": rk.get("min_spend"),
        "anomalies": negative_alerts,
        "anomaly_seasonal": _seasonal_peaks(anom),
        # sem histórico o detector não roda: a tela precisa dizer isso, em vez de "nenhuma anomalia"
        "anomaly_status": anom.get("status"), "anomaly_message": anom.get("message"),
        "anomaly_granularity": anom.get("granularity"),
        "anomaly_total": anom.get("counts", {}).get("total", 0),
    }
