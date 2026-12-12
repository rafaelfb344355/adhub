"""Recomendações priorizadas a partir dos modelos (determinístico, auditável).

Cada recomendação traz: problema ou oportunidade, motivo com os números,
ação prática, indicador relacionado e impacto estimado. O impacto é uma conta
simples e declarada (ex.: realocar X% da verba supondo que o ROAS se mantém),
nunca um número sem origem. A ordem é pelo impacto em dinheiro.

Na Fase 5 o agente de IA (LLM) passa a redigir as explicações a partir destes
mesmos objetos; os números continuam vindo daqui.
"""
from __future__ import annotations

from machine_learning.common import pt
from services import metrics, ml_service
from services.dashboard_service import load_context
from services.details_service import ranking
from services.filters import FilterSpec

REALLOC_FROM_PAUSE = 0.20
REALLOC_PLATFORM = 0.10
RECENT_PERIODS = 4


SYMBOLS = {"USD": "US$", "BRL": "R$", "EUR": "€", "GBP": "£"}


def _money(v, cur):
    return f"{SYMBOLS.get(cur, cur)} {pt(v, 0)}" if v is not None else "—"


def _pause_to_scale(cls: dict, cur: str) -> dict | None:
    s = {x["class"]: x for x in cls.get("summary", [])}
    pause, scale = s.get("Pausar"), s.get("Escalar")
    if not pause or not scale or not pause["count"] or not scale["count"] or pause["roas"] is None:
        return None
    moved = pause["ad_spend"] * REALLOC_FROM_PAUSE
    impact = moved * (scale["roas"] - pause["roas"])
    if impact <= 0:
        return None
    return {
        "id": "pause_to_scale", "kind": "oportunidade", "severity": "alta",
        "title": "Realocar verba das campanhas de pior retorno",
        "problem": (f"{pause['count']} campanhas classificadas como Pausar consomem {_money(pause['ad_spend'], cur)} "
                    f"com ROAS de {pt(pause['roas'], 2)}x."),
        "reason": (f"As {scale['count']} campanhas classificadas como Escalar têm ROAS de {pt(scale['roas'], 2)}x, "
                   f"{pt(scale['roas'] / pause['roas'], 1)} vezes maior, com CPA abaixo da mediana da conta."),
        "action": (f"Reduza a verba das campanhas em Pausar e teste realocar {pt(REALLOC_FROM_PAUSE * 100, 0)}% "
                   f"({_money(moved, cur)}) nas campanhas para Escalar, acompanhando o ROAS semana a semana."),
        "indicator": {"label": "ROAS Pausar vs. Escalar", "value": f"{pt(pause['roas'], 2)}x → {pt(scale['roas'], 2)}x"},
        "impact": {"value": impact, "text": f"até {_money(impact, cur)} de receita adicional"},
        "caveat": "Estimativa simples: supõe que as campanhas para Escalar mantêm o ROAS com mais verba, o que nem sempre acontece.",
        "link": "/detalhamento#segmentacao",
    }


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
        "caveat": "Cada plataforma atribui conversões pelo próprio modelo; parte da diferença de ROAS pode ser atribuição.",
        "link": "/comparativo?a=" + best["platform"] + "&b=" + worst["platform"],
    }


def _recent_anomalies(anom: dict, cur: str) -> list[dict]:
    if anom.get("status") != "ok":
        return []
    negatives = [a for a in anom["alerts"] if a["is_negative"]]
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
    by_platform = metrics.group(df, "platform")

    candidates = [_pause_to_scale(cls, cur), _platform_shift(by_platform, cur), _forecast_drop(fc, cur),
                  *_recent_anomalies(anom, cur), _ctr_fatigue(cls, cur)]
    recs = [c for c in candidates if c]
    sev = {"alta": 0, "média": 1, "baixa": 2}
    recs.sort(key=lambda r: (r["impact"]["value"] is None, -(r["impact"]["value"] or 0), sev.get(r["severity"], 3)))

    rk = ranking(df)
    negative_alerts = [a for a in anom.get("alerts", []) if a["is_negative"]][:6] if anom.get("status") == "ok" else []
    return {
        "status": "ok", "meta": meta,
        "source": "Modelos do AdHub (classificação, anomalias e previsão) aplicados aos seus dados",
        "top": recs[0] if recs else None,
        "recommendations": recs,
        "best_campaigns": rk.get("best", [])[:3],
        "worst_campaigns": rk.get("worst", [])[:3],
        "ranking_rule": rk.get("rule"), "ranking_min_spend": rk.get("min_spend"),
        "anomalies": negative_alerts,
        "anomaly_granularity": anom.get("granularity"),
        "anomaly_total": anom.get("counts", {}).get("total", 0),
    }
