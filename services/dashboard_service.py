from __future__ import annotations

import calendar
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import timedelta

import pandas as pd

from database.repositories import CampaignRepository, ModelResultRepository
from services import metrics
from services.filters import FilterSpec

KPI_KEYS = ("ad_spend", "revenue", "roas", "cpa", "ctr")
_loaded: ContextVar[dict | None] = ContextVar("recortes_lidos", default=None)


@contextmanager
def shared_reads():
    """Dentro do bloco, o mesmo recorte é lido uma vez só do banco, enquanto os dados do workspace não mudam."""
    token = _loaded.set({})
    try:
        yield
    finally:
        _loaded.reset(token)


def load_context(workspace_id: int, spec: FilterSpec) -> dict:
    """Recorte filtrado + metadados. Reutilizado pelo detalhamento e pelo agente."""
    cache = _loaded.get()
    if cache is None:
        return _load_context(workspace_id, spec)
    # Com a impressão na chave, uma importação no meio do bloco não deixa gravar um resultado velho como se fosse dos dados novos.
    key = workspace_id, spec, ModelResultRepository.fingerprint(workspace_id)
    if key not in cache:
        cache[key] = _load_context(workspace_id, spec)
    found = cache[key]
    return {**found, "frame": found["frame"].copy(), "notes": list(found["notes"])}


def _load_context(workspace_id: int, spec: FilterSpec) -> dict:
    from services import currency as fx
    df = CampaignRepository.load_frame(workspace_id, spec)
    df, currency, assumed, excluded, notes = fx.convert(df, workspace_id)
    if assumed and not df.empty:
        notes.append(f"A moeda dos dados não foi informada; valores tratados como {currency} (provisório).")
    for col, label in (("revenue", "receita"), ("conversions", "conversões"), ("impressions", "impressões")):
        if not df.empty and df[col].isna().any():
            share = df[col].isna().mean() * 100
            notes.append(f"{share:.0f}% dos registros não informam {label}; as métricas que dependem dela usam só os demais.")
    attribution = None
    n_platforms = int(df["platform"].nunique()) if not df.empty else 0
    if n_platforms > 1 and df["conversions"].notna().any():
        attribution = (f"As conversões somam {n_platforms} plataformas. Cada uma atribui vendas pelo próprio modelo, "
                       "então a mesma venda pode ser contada mais de uma vez no total. O prazo também muda: no padrão, o "
                       "Google Ads conta até 30 dias após o clique, o Mercado Ads, 14, e Meta e Shopee, 7. Prazo maior "
                       "aumenta o ROAS. Confira a configuração da sua conta antes de mover verba de uma plataforma para outra.")
    return {"frame": df, "currency": currency, "currency_assumed": assumed,
            "is_demo": bool(not df.empty and df["is_demo"].any()), "notes": notes, "attribution_note": attribution}


def previous_frame(workspace_id: int, spec: FilterSpec, currency: str):
    """Filtro e linhas do período anterior, de mesma duração. Sem linhas se os dados só começam depois do
    início dele (tolera 10%): comparar dez meses com dois mostraria uma alta que não existe."""
    from services import currency as fx
    length = (spec.end - spec.start).days + 1
    prev = spec.with_period(spec.start - timedelta(days=length), spec.start - timedelta(days=1))
    past = CampaignRepository.load_frame(workspace_id, prev.with_period(None, prev.end))
    if past.empty or (past["date"].min().date() - prev.start).days > length * 0.1:
        return prev, past.iloc[:0]
    df, *_ = fx.convert(past[past["date"] >= pd.Timestamp(prev.start)], workspace_id)
    return prev, df[df["currency"] == currency]


def overview(workspace_id: int, spec: FilterSpec) -> dict:
    has_any = CampaignRepository.count(workspace_id) > 0
    ctx = load_context(workspace_id, spec)
    df = ctx["frame"]
    meta = {"currency": ctx["currency"], "currency_assumed": ctx["currency_assumed"],
            "is_demo": ctx["is_demo"], "notes": ctx["notes"], "attribution_note": ctx["attribution_note"],
            "filters": spec.to_dict(),
            "has_any_data": has_any}
    if df.empty:
        return {"empty": True, "meta": meta}

    first, last = df["date"].min().date(), df["date"].max().date()
    meta["period"] = {"start": first.isoformat(), "end": last.isoformat()}

    kpis = metrics.aggregate(df)
    comparison = None
    if spec.start and spec.end:  # período explícito: compara com o período anterior de mesma duração
        prev_spec, prev_df = previous_frame(workspace_id, spec, ctx["currency"])
        if not prev_df.empty:
            prev = metrics.aggregate(prev_df)
            comparison = {
                "period": {"start": prev_spec.start.isoformat(), "end": prev_spec.end.isoformat()},
                "values": {k: prev[k] for k in KPI_KEYS},
                "change_pct": {k: metrics.pct_change(kpis[k], prev[k]) for k in KPI_KEYS},
            }

    if comparison:
        comparison["kind"] = "previous_period"
        comparison["label"] = "vs. período anterior"
    else:
        comparison = _last_month_comparison(df)

    return {
        "empty": False,
        "meta": meta,
        "kpis": kpis,
        "comparison": comparison,
        "monthly": metrics.monthly(df),
        "by_platform": _platform_rows(workspace_id, df),
    }


def _platform_rows(workspace_id: int, df) -> list[dict]:
    """As maiores plataformas em investimento e, se houver mais, um grupo "Outras" somado."""
    from services import platform_service, platforms as cat
    rows = sorted(metrics.group(df, "platform"), key=lambda r: -(r["ad_spend"] or 0))
    custom = platform_service.custom_categories(workspace_id)
    for r in rows:
        r["category"] = cat.category_of(r["platform"], custom)
    if len(rows) <= cat.MAX_SERIES + 1:
        return rows
    top, rest = rows[:cat.MAX_SERIES], rows[cat.MAX_SERIES:]
    names = [r["platform"] for r in rest]
    other = metrics.aggregate(df[df["platform"].isin(names)])
    total = df["ad_spend"].sum(min_count=1)
    other.update(platform="Outras", category="other", is_other=True, members=names,
                 spend_share=metrics.clean(other["ad_spend"] / total * 100) if other["ad_spend"] and total else None)
    return top + [other]


def last_full_months(df):
    """Linhas do último mês COMPLETO e do mês anterior, com os dois períodos; None se faltar um deles."""
    last = df["date"].max()
    months = df["date"].dt.to_period("M")
    end = last.to_period("M")
    if last.day < calendar.monthrange(last.year, last.month)[1] - 3:
        end -= 1  # último mês incompleto: não compara
    cur, prev = df[months == end], df[months == end - 1]
    if cur.empty or prev.empty:
        return None
    return cur, prev, end


def month_label(end) -> str:
    """"dez/25 vs. nov/25"."""
    lab = lambda p: f"{metrics.MONTHS_PT[p.month - 1]}/{str(p.year)[2:]}"
    return f"{lab(end)} vs. {lab(end - 1)}"


def _last_month_comparison(df) -> dict | None:
    """Sem período explícito: último mês completo contra o mês anterior."""
    months = last_full_months(df)
    if months is None:
        return None
    cur, prev, end = months
    a, b = metrics.aggregate(cur), metrics.aggregate(prev)
    return {"kind": "last_month", "label": month_label(end),
            "period": {"start": str(end - 1), "end": str(end)},
            "current": {k: a[k] for k in KPI_KEYS}, "values": {k: b[k] for k in KPI_KEYS},
            "change_pct": {k: metrics.pct_change(a[k], b[k]) for k in KPI_KEYS}}


def filter_options(workspace_id: int) -> dict:
    from services import platform_service
    return {**CampaignRepository.filter_options(workspace_id), "platform_colors": platform_service.colors(workspace_id)}
