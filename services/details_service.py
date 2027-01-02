"""Detalhamento: agrupamentos, comparação entre segmentos e melhores/piores campanhas."""
from __future__ import annotations

import pandas as pd

from database.repositories import CampaignRepository
from services import metrics
from services.dashboard_service import load_context
from services.filters import FilterSpec
from services.segments import DIMENSIONS, DimensionError, add_campaign_key, prepare, validate_dimension

MAX_ROWS = 2000
RANK_SIZE = 5
MIN_RANKABLE = 4
TREND_SERIES = 5


def _meta(ctx: dict, spec: FilterSpec) -> dict:
    return {"currency": ctx["currency"], "currency_assumed": ctx["currency_assumed"],
            "is_demo": ctx["is_demo"], "notes": ctx["notes"], "filters": spec.to_dict()}


def breakdown(workspace_id: int, spec: FilterSpec, group_by: list[str]) -> dict:
    if not 1 <= len(group_by) <= 2 or len(set(group_by)) != len(group_by):
        raise DimensionError("Escolha uma ou duas dimensões diferentes para agrupar.")
    for d in group_by:
        validate_dimension(d)

    ctx = load_context(workspace_id, spec)
    df = ctx["frame"]
    meta = _meta(ctx, spec)
    meta["has_any_data"] = CampaignRepository.count(workspace_id) > 0
    if df.empty:
        return {"empty": True, "meta": meta}

    df, rule = prepare(df, group_by)
    meta["campaign_rule"] = rule
    meta["period"] = {"start": df["date"].min().date().isoformat(), "end": df["date"].max().date().isoformat()}

    totals = metrics.aggregate(df)
    rows = metrics.group(df, group_by)
    rows.sort(key=lambda r: -(r["ad_spend"] or 0))
    truncated = len(rows) > MAX_ROWS

    out = {
        "empty": False,
        "meta": meta,
        "group_by": [{"key": d, "label": DIMENSIONS[d]} for d in group_by],
        "totals": totals,
        "rows": rows[:MAX_ROWS],
        "row_count": len(rows),
        "truncated": truncated,
        "trend": _trend(df, group_by[0]) if len(group_by) == 1 else None,
        "ranking": ranking(df),
    }
    return out


def _trend(df: pd.DataFrame, dim: str) -> dict:
    """ROAS mensal dos maiores segmentos (por investimento) da dimensão."""
    spend = df.groupby(dim)["ad_spend"].sum().sort_values(ascending=False)
    keep = list(spend.index[:TREND_SERIES])
    months = metrics.monthly(df)
    labels = [m["label"] for m in months]
    keys = [m["month"] for m in months]
    series = []
    for value in keep:
        part = metrics.monthly(df[df[dim] == value])
        by_month = {m["month"]: m["roas"] for m in part}
        series.append({"name": value, "values": [by_month.get(k) for k in keys]})
    return {"dimension": dim, "labels": labels, "series": series,
            "omitted": max(0, len(spend) - len(keep))}


def ranking(df: pd.DataFrame) -> dict:
    """Melhores e piores campanhas por ROAS, só entre as com investimento relevante.

    Limite: investimento >= mediana das campanhas do recorte. Evita que uma
    campanha com gasto irrisório e uma venda apareça como a "melhor". Entram nas
    melhores só as com ROAS acima da média do recorte, e nas piores só as abaixo:
    é a mesma regra de cor da tabela do Detalhamento.
    """
    df, rule = add_campaign_key(df)
    camp = pd.DataFrame(metrics.group(df, "campaign"))
    base = {"rule": rule, "best": [], "worst": [], "eligible": 0, "total": int(len(camp)), "min_spend": None}
    if camp.empty:
        return base
    camp = camp[camp["roas"].notna()]
    threshold = float(camp["ad_spend"].median()) if len(camp) else None
    eligible = camp[camp["ad_spend"] >= threshold] if threshold is not None else camp
    base.update(eligible=int(len(eligible)), min_spend=metrics.clean(threshold))
    if len(eligible) < MIN_RANKABLE:
        base["insufficient"] = True
        return base
    cols = ["campaign", "ad_spend", "revenue", "roas", "cpa", "ctr", "conversions"]
    ordered = eligible.sort_values(["roas", "ad_spend"], ascending=[False, False])
    n = min(RANK_SIZE, len(ordered) // 2)
    as_list = lambda frame: [{k: metrics.clean(v) for k, v in r.items()} for r in frame[cols].to_dict("records")]
    top, bottom = ordered.head(n), ordered.tail(n).iloc[::-1]
    average = metrics.aggregate(df)["roas"]
    base["best"] = as_list(top[top["roas"] > average])
    base["worst"] = as_list(bottom[bottom["roas"] < average])
    return base
