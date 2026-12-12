"""Decomposição da variação do ROAS entre dois períodos.

ROAS total = Σ (participação no investimento_i × ROAS_i). Entre o período
anterior (0) e o atual (1), a variação de cada segmento i se divide em:

  efeito taxa = participação_0 × (ROAS_1 − ROAS_0)   → o segmento rendeu mais/menos
  efeito mix  = (participação_1 − participação_0) × ROAS_1 → a verba mudou de lugar

A soma dos dois efeitos em todos os segmentos é exatamente a variação do ROAS
total, então a explicação fecha a conta (testado). É o que o agente usa para
responder "por que o ROAS caiu em dezembro?" sem especular.
"""
from __future__ import annotations

import pandas as pd

from services.metrics import MONTHS_PT, clean

DIMENSIONS = {"platform": "plataforma", "campaign_type": "tipo de campanha", "country": "país", "industry": "setor"}


def _shares(df: pd.DataFrame, dim: str) -> pd.DataFrame:
    pair = df[df["revenue"].notna() & df["ad_spend"].notna()]
    g = pair.groupby(dim).agg(spend=("ad_spend", "sum"), revenue=("revenue", "sum"))
    total = g["spend"].sum()
    g["share"] = g["spend"] / total if total else 0.0
    g["roas"] = (g["revenue"] / g["spend"]).where(g["spend"] > 0)
    return g


def decompose(prev: pd.DataFrame, cur: pd.DataFrame, dim: str) -> dict:
    a, b = _shares(prev, dim), _shares(cur, dim)
    keys = a.index.union(b.index)
    a, b = a.reindex(keys).fillna({"spend": 0, "revenue": 0, "share": 0}), b.reindex(keys).fillna({"spend": 0, "revenue": 0, "share": 0})
    roas0 = (a["revenue"].sum() / a["spend"].sum()) if a["spend"].sum() else None
    roas1 = (b["revenue"].sum() / b["spend"].sum()) if b["spend"].sum() else None
    rows = []
    for k in keys:
        r0, r1 = a.loc[k, "roas"], b.loc[k, "roas"]
        s0, s1 = a.loc[k, "share"], b.loc[k, "share"]
        if pd.isna(r1):          # segmento sumiu: perde a contribuição anterior inteira
            rate, mix = 0.0, -s0 * (r0 if pd.notna(r0) else 0)
        elif pd.isna(r0):        # segmento novo: entra só pelo mix
            rate, mix = 0.0, s1 * r1
        else:
            rate, mix = s0 * (r1 - r0), (s1 - s0) * r1
        rows.append({"segment": str(k), "roas_prev": clean(r0), "roas_cur": clean(r1),
                     "share_prev_pct": clean(s0 * 100), "share_cur_pct": clean(s1 * 100),
                     "rate_effect": clean(rate), "mix_effect": clean(mix), "total_effect": clean(rate + mix)})
    rows.sort(key=lambda r: -abs(r["total_effect"] or 0))
    return {"dimension": dim, "dimension_label": DIMENSIONS.get(dim, dim),
            "roas_prev": clean(roas0), "roas_cur": clean(roas1),
            "change": clean(roas1 - roas0) if roas0 is not None and roas1 is not None else None,
            "segments": rows}


def monthly_drivers(df: pd.DataFrame, top: int = 3) -> list[dict]:
    """Para cada mês (a partir do 2º): variação do ROAS e os maiores responsáveis por dimensão."""
    if df.empty:
        return []
    months = df["date"].dt.to_period("M")
    periods = sorted(months.unique())
    out = []
    for prev, cur in zip(periods, periods[1:]):
        p, c = df[months == prev], df[months == cur]
        entry = {"month": str(cur), "label": f"{MONTHS_PT[cur.month - 1]}/{str(cur.year)[2:]}",
                 "vs": f"{MONTHS_PT[prev.month - 1]}/{str(prev.year)[2:]}", "drivers": {}}
        for dim in DIMENSIONS:
            if dim not in df or df[dim].nunique() < 2:
                continue
            d = decompose(p, c, dim)
            entry["roas_prev"], entry["roas_cur"], entry["roas_change"] = d["roas_prev"], d["roas_cur"], d["change"]
            entry["drivers"][dim] = [{k: s[k] for k in ("segment", "roas_prev", "roas_cur", "share_prev_pct", "share_cur_pct",
                                                        "rate_effect", "mix_effect", "total_effect")} for s in d["segments"][:top]]
        if "roas_change" not in entry:
            pr = p["revenue"].sum() / p["ad_spend"].sum() if p["ad_spend"].sum() else None
            cr = c["revenue"].sum() / c["ad_spend"].sum() if c["ad_spend"].sum() else None
            entry.update(roas_prev=clean(pr), roas_cur=clean(cr), roas_change=clean(cr - pr) if pr and cr else None)
        out.append(entry)
    return out
