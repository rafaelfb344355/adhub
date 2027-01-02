"""Fonte única de cálculo de KPIs.

Regras:
- Razões são calculadas sobre somas (ROAS = Σ receita / Σ investimento), nunca
  como média de razões diárias.
- Cada razão usa apenas linhas em que numerador E denominador existem; assim um
  registro sem receita não "dilui" o ROAS com investimento sem par.
- Somas de colunas totalmente ausentes resultam em None (não 0).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

BASE = ("ad_spend", "revenue", "impressions", "clicks", "conversions")
RATIOS = {  # nome: (numerador, denominador, escala)
    "roas": ("revenue", "ad_spend", 1.0),
    "cpa": ("ad_spend", "conversions", 1.0),
    "ctr": ("clicks", "impressions", 100.0),
    "cpc": ("ad_spend", "clicks", 1.0),
    "acos": ("ad_spend", "revenue", 100.0),   # retail media: investimento ÷ vendas atribuídas (%)
}
# Com menos receita coberta que isto (%), a sobra falaria só de uma parte: um produto que perde, o único com custo
# informado, faria a campanha inteira parecer no prejuízo. Vale para os alertas, o agente, a previsão e a tela.
MIN_COST_COVERAGE = 80.0

MONTHS_PT = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]


SYMBOLS = {"USD": "US$", "BRL": "R$", "EUR": "€", "GBP": "£"}


def share_text(pct: float) -> str:
    """Parte da receita com custo, sem casas. 79,6% não pode aparecer como os 80% que faltaram."""
    return f"{min(round(pct), MIN_COST_COVERAGE - 1) if pct < MIN_COST_COVERAGE else round(pct):.0f}%"


def symbol(code: str | None) -> str:
    """Símbolo usado nos textos: R$ em vez de BRL; moedas sem símbolo comum ficam com o código."""
    return SYMBOLS.get(code, code or "")


def clean(value):
    """Converte NaN/inf/numpy para tipos JSON (None para ausente)."""
    if value is None:
        return None
    if isinstance(value, (np.floating, float)):
        return None if (math.isnan(value) or math.isinf(value)) else float(value)
    if isinstance(value, np.integer):
        return int(value)
    return value


def _ratio(df: pd.DataFrame, num: str, den: str, scale: float):
    mask = df[num].notna() & df[den].notna()
    n, d = df.loc[mask, num].sum(), df.loc[mask, den].sum()
    return clean(n / d * scale) if mask.any() and d > 0 else None


def aggregate(df: pd.DataFrame) -> dict:
    out = {c: clean(df[c].sum(min_count=1)) if c in df else None for c in BASE}
    for name, (num, den, scale) in RATIOS.items():
        out[name] = _ratio(df, num, den, scale)
    out["rows"] = int(len(df))
    return out


def group(df: pd.DataFrame, by: str | list[str]) -> list[dict]:
    by = [by] if isinstance(by, str) else by
    if df.empty:
        return []
    total_spend = df["ad_spend"].sum(min_count=1)
    # Mesmas contas de aggregate(), de uma vez para todos os grupos: com centenas de campanhas,
    # chamar aggregate() por grupo levava segundos.
    parts = {c: df[c] for c in BASE if c in df}
    for name, (num, den, _) in RATIOS.items():
        both = df[num].notna() & df[den].notna()
        parts[f"{name}_num"], parts[f"{name}_den"] = df[num].where(both), df[den].where(both)
    grouped = pd.DataFrame(parts).astype(float).groupby([df[c] for c in by], sort=True, dropna=False)
    sums, sizes = grouped.sum(min_count=1), grouped.size()
    rows = []
    for key, size, r in zip(sums.index, sizes, sums.to_dict("records")):
        agg = {c: clean(r[c]) if c in r else None for c in BASE}
        for name, (_, _, scale) in RATIOS.items():
            n, d = r[f"{name}_num"], r[f"{name}_den"]
            agg[name] = clean(n / d * scale) if d > 0 else None
        agg["rows"] = int(size)
        agg["spend_share"] = clean(agg["ad_spend"] / total_spend * 100) if agg["ad_spend"] is not None and total_spend else None
        # Métricas que o grupo não informa (ex.: cliques numa plataforma de áudio): "não disponível", não zero.
        agg["unavailable"] = [c for c in BASE if agg[c] is None]
        rows.append({**dict(zip(by, key if isinstance(key, tuple) else (key,))), **agg})
    return rows


def monthly(df: pd.DataFrame) -> list[dict]:
    if df.empty:
        return []
    periods = df["date"].dt.to_period("M")
    out = []
    for p, part in df.groupby(periods, sort=True):
        agg = aggregate(part)
        out.append({"month": str(p), "label": f"{MONTHS_PT[p.month - 1]}/{str(p.year)[2:]}", **agg})
    return out


def pct_change(current, previous):
    if current is None or previous in (None, 0):
        return None
    return clean((current - previous) / abs(previous) * 100)


def choose_currency(df: pd.DataFrame) -> tuple[pd.DataFrame, str, bool, int]:
    """Totais só fazem sentido numa moeda. Mantém a moeda com mais investimento."""
    if df.empty:
        return df, "USD", True, 0
    by_cur = df.groupby("currency")["ad_spend"].sum()
    main = by_cur.idxmax()
    kept = df[df["currency"] == main]
    assumed = bool(kept["currency_assumed"].any())
    return kept, str(main), assumed, int(len(df) - len(kept))
