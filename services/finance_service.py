"""Rentabilidade: receita, investimento, resultado sobre a mídia, ROI, ROAS, CPA, CAC, ticket médio,
lucro e margem.

Definições (todas verificáveis nos testes):
- Resultado sobre a mídia = receita − investimento em mídia. NÃO é lucro: ignora custo dos
  produtos e outros custos.
- ROI de mídia (%) = (receita − investimento) ÷ investimento × 100.
- ROAS = receita ÷ investimento.  CPA = investimento ÷ conversões.
- CAC = investimento ÷ novos clientes (só com a coluna de novos clientes; senão, indisponível).
- Ticket médio = receita ÷ conversões.
- Lucro bruto = receita − custo dos produtos, nas linhas que trazem o custo dos produtos.
- Sobra depois da mídia = lucro bruto − investimento, nas mesmas linhas. Ainda não desconta taxas do
  marketplace, frete e impostos.
- ROAS de equilíbrio = receita ÷ lucro bruto: abaixo dele, a margem do produto não paga o anúncio.
- Sobra, ROAS de equilíbrio e lucro líquido só saem quando os custos cobrem ao menos MIN_COST_COVERAGE da receita.
- Lucro líquido (estimado) = receita − custo dos produtos − outros custos − investimento, nas
  linhas que trazem os dois custos. A cobertura (quanto da receita tem custos informados) é
  sempre devolvida: lucro bruto calculado sobre 30% da receita não representa o negócio inteiro.
Razões são sempre razão das somas, nunca média de razões.
"""
from __future__ import annotations

from datetime import timedelta

import pandas as pd

from services.dashboard_service import last_full_months, load_context, month_label, previous_frame
from services.filters import FilterSpec
from services.metrics import clean, pct_change
from services.segments import add_campaign_key

GROUPS = {"platform": "Plataforma", "campaign": "Campanha", "product": "Produto", "country": "País",
          "industry": "Setor", "campaign_type": "Tipo de campanha"}
# Com menos receita coberta que isto (%), a sobra falaria só de uma parte: um produto que perde, o único com custo
# informado, faria a campanha inteira parecer no prejuízo. Vale para os alertas, o agente e a tela.
MIN_COST_COVERAGE = 80.0
KEYS = ("revenue", "ad_spend", "media_result", "media_roi_pct", "roas", "cpa", "cac", "avg_ticket", "conversions",
        "gross_profit", "gross_margin_pct", "after_media", "breakeven_roas", "net_profit", "net_margin_pct")


def _div(a, b, scale=1.0):
    return clean(a / b * scale) if a is not None and b not in (None, 0) and pd.notna(a) and pd.notna(b) else None


def _enough(share: float | None) -> bool:
    return share is None or share >= MIN_COST_COVERAGE          # None: nada foi vendido, não há receita sem custo


def after_media_by(df: pd.DataFrame, keys: list) -> pd.Series:
    """Sobra depois da mídia de cada grupo, pela regra de compute(); vazia onde falta o custo dos produtos."""
    known = df["cogs"].notna() & df["revenue"].notna()
    t = pd.DataFrame({"left": df["revenue"] - df["cogs"] - df["ad_spend"].fillna(0), "known": df["revenue"].where(known),
                      "revenue": df["revenue"]}).groupby(keys).sum(min_count=1)
    return t["left"].where(~(t["known"] / t["revenue"] * 100 < MIN_COST_COVERAGE))


def compute(df: pd.DataFrame) -> dict:
    if df.empty:
        return {k: None for k in KEYS} | {"coverage": {}}
    rev = df["revenue"].sum(min_count=1)
    spend = df["ad_spend"].sum(min_count=1)
    conv = df["conversions"].sum(min_count=1)
    out = {"revenue": clean(rev), "ad_spend": clean(spend), "conversions": clean(conv)}
    out["media_result"] = clean(rev - spend) if pd.notna(rev) and pd.notna(spend) else None
    out["media_roi_pct"] = _div(rev - spend if pd.notna(rev) else None, spend, 100)
    out["roas"] = _div(rev, spend)
    out["cpa"] = _div(spend, conv)
    out["avg_ticket"] = _div(rev, conv)
    cov = {}
    nc = df[df["new_customers"].notna()] if "new_customers" in df else df.iloc[0:0]
    out["cac"] = _div(nc["ad_spend"].sum(), nc["new_customers"].sum()) if len(nc) else None
    cov["cac_spend_pct"] = _div(nc["ad_spend"].sum(), spend, 100) if len(nc) else 0.0
    g = df[df["cogs"].notna() & df["revenue"].notna()] if "cogs" in df else df.iloc[0:0]
    out["gross_profit"] = out["gross_margin_pct"] = out["after_media"] = out["breakeven_roas"] = None
    cov["gross_revenue_pct"] = _div(g["revenue"].sum(), rev, 100) if len(g) else 0.0
    if len(g):
        g_rev, g_spend = g["revenue"].sum(), g["ad_spend"].sum()
        gross = g_rev - g["cogs"].sum()
        out["gross_profit"] = clean(gross)
        out["gross_margin_pct"] = _div(gross, g_rev, 100)
        cov["gross_roas"] = _div(g_rev, g_spend)          # o ROAS a comparar com o de equilíbrio: o das mesmas linhas
        if _enough(cov["gross_revenue_pct"]):
            out["after_media"] = clean(gross - g_spend)
            out["breakeven_roas"] = _div(g_rev, gross) if gross > 0 else None
    n = g[g["other_costs"].notna()] if len(g) and "other_costs" in g else g.iloc[0:0]
    out["net_profit"] = out["net_margin_pct"] = None
    cov["net_revenue_pct"] = _div(n["revenue"].sum(), rev, 100) if len(n) else 0.0
    if len(n) and _enough(cov["net_revenue_pct"]):
        n_rev = n["revenue"].sum()
        profit = n_rev - n["cogs"].sum() - n["other_costs"].sum() - n["ad_spend"].sum()
        out["net_profit"] = clean(profit)
        out["net_margin_pct"] = _div(profit, n_rev, 100)
    out["coverage"] = cov
    return out


def _notes(cur: dict) -> list[str]:
    cov = cur.get("coverage", {})
    gross = cov.get("gross_revenue_pct")
    notes = ["Resultado sobre a mídia = receita − investimento em mídia. Não é lucro: não inclui custo dos produtos nem outros custos."]
    if not gross:
        notes.append("Lucro e margem indisponíveis: os dados não trazem custo dos produtos. Importe uma coluna "
                     "como 'custo_produtos' (e 'outros_custos' para o lucro líquido).")
    elif gross < MIN_COST_COVERAGE:
        notes.append(f"Só {gross:.0f}% da receita tem custo dos produtos, e o lucro bruto vale só para essa parte. A sobra, o ROAS de "
                     f"equilíbrio e o lucro líquido aparecem a partir de {MIN_COST_COVERAGE:.0f}%: importe o custo que falta.")
    elif gross < 99.5:
        notes.append(f"Lucro bruto, sobra e ROAS de equilíbrio calculados sobre {gross:.0f}% da receita (linhas com custo dos produtos)"
                     + (f", que teve ROAS de {cov['gross_roas']:.2f}x.".replace(".", ",", 1) if cov.get("gross_roas") else "."))
    if gross and cur.get("after_media") is not None and cur.get("net_profit") is None:
        notes.append("Sobra depois da mídia = receita − custo dos produtos − anúncios. Ainda faltam taxas do marketplace, frete e "
                     "impostos: importe a coluna 'outros_custos' para ver o lucro líquido.")
    if not cov.get("cac_spend_pct"):
        notes.append("CAC indisponível: os dados não trazem novos clientes (coluna 'novos_clientes').")
    return notes


def summary(workspace_id: int, spec: FilterSpec, whole_period: bool = False) -> dict:
    """Sem período no filtro: últimos 30 dias (agente e e-mail) ou, com whole_period, tudo (tela, igual à Visão geral).
    Só com início ou só com fim, vale o período pedido até onde os dados vão."""
    ctx = load_context(workspace_id, spec)
    df = ctx["frame"]
    cur = compute(df)
    comparison = None
    if spec.start and spec.end:
        window = spec
    elif (whole_period or spec.start or spec.end) and not df.empty:
        window = None
        cur["period"] = _open_span(spec, df)
        months = last_full_months(df)
        if months:
            a, b, end = compute(months[0]), compute(months[1]), months[2]
            comparison = {"label": month_label(end), "values": {k: b[k] for k in KEYS},
                          "change_pct": {k: pct_change(a[k], b[k]) for k in KEYS}}
    elif not df.empty:                      # sem período: últimos 30 dias dos dados vs. 30 anteriores
        end = df["date"].max()
        start = end - timedelta(days=29)
        cur = compute(df[df["date"] >= start])
        window = spec.with_period(start.date(), end.date())
        cur["period"] = {"start": start.date().isoformat(), "end": end.date().isoformat(), "label": "últimos 30 dias dos dados"}
    else:
        window = None
    if window is not None:
        prev_spec, prev_df = previous_frame(workspace_id, window, ctx["currency"])
        if not prev_df.empty:
            prev = compute(prev_df)
            comparison = {"period": {"start": prev_spec.start.isoformat(), "end": prev_spec.end.isoformat()},
                          "values": {k: prev[k] for k in KEYS},
                          "change_pct": {k: pct_change(cur[k], prev[k]) for k in KEYS}}
    return {"current": cur, "comparison": comparison, "notes": _notes(cur) + ctx["notes"],
            "meta": {"currency": ctx["currency"], "is_demo": ctx["is_demo"], "filters": spec.to_dict()}}


def _span(df: pd.DataFrame, label: str) -> dict:
    return {"start": df["date"].min().date().isoformat(), "end": df["date"].max().date().isoformat(), "label": label}


def _open_span(spec: FilterSpec, df: pd.DataFrame) -> dict:
    return _span(df, "período dos filtros" if spec.start or spec.end else "todo o período")


def _default_window(spec: FilterSpec, df: pd.DataFrame):
    """Recorte do agente sem período nos filtros: últimos 30 dias dos dados, como em summary()."""
    if spec.start or spec.end or df.empty:
        return df, None
    recent = df[df["date"] >= df["date"].max() - timedelta(days=29)]
    return recent, _span(recent, "últimos 30 dias dos dados")


def breakdown(workspace_id: int, spec: FilterSpec, group_by: str) -> dict:
    if group_by not in GROUPS:
        raise ValueError("Agrupamento inválido.")
    ctx = load_context(workspace_id, spec)
    df = ctx["frame"]
    period = None if (spec.start and spec.end) or df.empty else _open_span(spec, df)
    if group_by == "campaign":
        df, _ = add_campaign_key(df)
    if group_by == "product":
        df = df[df["product"].notna()] if not df.empty else df
    rows, partial = [], False
    if not df.empty:
        total_spend = df["ad_spend"].sum()
        for key, part in df.groupby(group_by, dropna=False):
            r = compute(part)
            partial |= 0 < (r.pop("coverage").get("gross_revenue_pct") or 0) < 99.5
            rows.append({"key": str(key), **r, "spend_share": _div(part["ad_spend"].sum(), total_spend, 100)})
        rows.sort(key=lambda r: -(r["ad_spend"] or 0))
    msg = None
    if group_by == "product" and not rows:
        msg = "Os dados não trazem produto. Importe uma coluna 'produto' (ou 'sku') para comparar produtos."
    note = (f"Sobra e ROAS de equilíbrio usam só as vendas com custo dos produtos e aparecem quando elas são pelo menos "
            f"{MIN_COST_COVERAGE:.0f}% da receita.") if partial else None
    return {"group_by": group_by, "label": GROUPS[group_by], "rows": rows, "message": msg, "note": note, "period": period,
            "meta": {"currency": ctx["currency"], "is_demo": ctx["is_demo"]}}
