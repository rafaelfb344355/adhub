"""Comparativo A vs. B na mesma dimensão (plataforma, tipo, país, setor ou campanha).

Os filtros globais continuam valendo, exceto o da própria dimensão comparada
(comparar Google vs. TikTok com o filtro "só TikTok" não faria sentido). Para
campanhas, valem só o período: a campanha já carrega as outras dimensões.
"""
from __future__ import annotations

from dataclasses import replace

from services import metrics
from services.dashboard_service import load_context
from services.filters import FilterSpec
from services.segments import BASE_DIMENSIONS, DIMENSIONS, DimensionError, prepare, validate_dimension

METRICS = ["ad_spend", "revenue", "roas", "cpa", "ctr", "cpc", "conversions", "impressions", "clicks"]
# Só métricas de eficiência têm "melhor". Receita e conversões crescem com o investimento,
# então são tratadas como volume (comparar volume premiaria quem gastou mais).
HIGHER_IS_BETTER = {"roas": True, "ctr": True, "cpa": False, "cpc": False,
                    "revenue": None, "conversions": None, "ad_spend": None, "impressions": None, "clicks": None}
LABELS = {"ad_spend": "investimento", "revenue": "receita", "roas": "ROAS", "cpa": "CPA", "ctr": "CTR",
          "cpc": "CPC", "conversions": "conversões", "impressions": "impressões", "clicks": "cliques"}
EFFICIENCY = ("roas", "cpa", "ctr", "cpc")   # pontos fortes/fracos: só eficiência
VOLUME = ("ad_spend", "revenue", "conversions")
MEANINGFUL_PCT = 5.0
UNBALANCED_RATIO = 0.1


def scope_spec(spec: FilterSpec, dimension: str) -> FilterSpec:
    if dimension == "campaign":
        return FilterSpec(start=spec.start, end=spec.end)
    return replace(spec, **{dimension: ()})


def entities(workspace_id: int, spec: FilterSpec, dimension: str) -> dict:
    """Valores disponíveis para A e B, ordenados por investimento."""
    validate_dimension(dimension)
    ctx = load_context(workspace_id, scope_spec(spec, dimension))
    df, rule = prepare(ctx["frame"], [dimension])
    if df.empty:
        return {"dimension": dimension, "values": [], "campaign_rule": rule}
    spend = df.groupby(dimension)["ad_spend"].sum().sort_values(ascending=False)
    return {"dimension": dimension, "campaign_rule": rule,
            "values": [{"value": k, "ad_spend": metrics.clean(v)} for k, v in spend.items()]}


def _diff(a, b):
    """Diferença de A em relação a B, em %."""
    return metrics.pct_change(a, b)


def compare(workspace_id: int, spec: FilterSpec, dimension: str, a: str, b: str) -> dict:
    validate_dimension(dimension)
    if not a or not b:
        raise DimensionError("Escolha os dois elementos para comparar.")
    if a == b:
        raise DimensionError("Escolha dois elementos diferentes.")

    scoped = scope_spec(spec, dimension)
    ctx = load_context(workspace_id, scoped)
    df, rule = prepare(ctx["frame"], [dimension])
    meta = {"currency": ctx["currency"], "currency_assumed": ctx["currency_assumed"],
            "is_demo": ctx["is_demo"], "notes": list(ctx["notes"]), "filters": scoped.to_dict(),
            "dimension": dimension, "dimension_label": DIMENSIONS[dimension], "campaign_rule": rule,
            "ignored_filters": [DIMENSIONS[d] for d in BASE_DIMENSIONS
                                if getattr(spec, d) and not getattr(scoped, d)]}

    sides = {}
    for key, value in (("a", a), ("b", b)):
        part = df[df[dimension] == value] if not df.empty else df
        if part.empty:
            raise LookupError(f"'{value}' não tem dados no período e filtros escolhidos.")
        sides[key] = {"name": value, "metrics": metrics.aggregate(part), "monthly": metrics.monthly(part)}

    ma, mb = sides["a"]["metrics"], sides["b"]["metrics"]
    rows, strengths = [], {"a": [], "b": []}
    for m in METRICS:
        diff = _diff(ma[m], mb[m])
        better = None
        hib = HIGHER_IS_BETTER[m]
        if hib is not None and ma[m] is not None and mb[m] is not None and ma[m] != mb[m]:
            if diff is None or abs(diff) >= MEANINGFUL_PCT:      # abaixo disso os dois são equivalentes
                better = "a" if (ma[m] > mb[m]) == hib else "b"
                if diff is not None:
                    strengths[better].append(m)
        rows.append({"metric": m, "a": ma[m], "b": mb[m], "diff_pct": diff, "better": better,
                     "higher_is_better": hib})

    # ROAS mensal alinhado nos mesmos meses para os dois lados
    months = sorted({x["month"] for s in sides.values() for x in s["monthly"]})
    labels = {x["month"]: x["label"] for s in sides.values() for x in s["monthly"]}
    roas_series = {k: {x["month"]: x["roas"] for x in s["monthly"]} for k, s in sides.items()}

    if ma["ad_spend"] and mb["ad_spend"]:
        ratio = min(ma["ad_spend"], mb["ad_spend"]) / max(ma["ad_spend"], mb["ad_spend"])
        if ratio < UNBALANCED_RATIO:
            meta["notes"].append("Os investimentos são muito diferentes (um é menos de 10% do outro); "
                                 "taxas do lado menor são menos estáveis.")
    if dimension == "platform":
        meta["notes"].append("Cada plataforma atribui conversões pelo próprio modelo; uma mesma venda pode "
                             "ser contada por mais de uma. Compare ROAS entre plataformas com essa ressalva.")

    return {
        "meta": meta,
        "a": {"name": a, "metrics": ma},
        "b": {"name": b, "metrics": mb},
        "rows": rows,
        "strengths": {k: [LABELS[m] for m in v] for k, v in strengths.items()},
        "volume": [{"metric": m, "label": LABELS[m], "larger": ("a" if (ma[m] or 0) > (mb[m] or 0) else "b"),
                    "diff_pct": _diff(ma[m], mb[m])} for m in VOLUME
                   if ma[m] is not None and mb[m] is not None and ma[m] != mb[m]],
        "roas_monthly": {"months": months, "labels": [labels[m] for m in months],
                         "a": [roas_series["a"].get(m) for m in months],
                         "b": [roas_series["b"].get(m) for m in months]},
    }
