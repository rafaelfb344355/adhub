"""Utilidades compartilhadas pelos modelos (formatação pt-BR e features de campanha)."""
from __future__ import annotations

import numpy as np
import pandas as pd


def pt(value: float, digits: int = 1) -> str:
    """12345.6 -> '12.345,6' (texto em português dentro das explicações)."""
    s = f"{value:,.{digits}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def plural(n: int, one: str, many: str) -> str:
    """plural(1, 'linha', 'linhas') -> '1 linha'; plural(1200, ...) -> '1.200 linhas'."""
    return f"{pt(n, 0)} {one if n == 1 else many}"


def entity_features(df: pd.DataFrame, key: str) -> pd.DataFrame:
    """Métricas agregadas por entidade (campanha, país x setor...), razões sobre somas."""
    g = df.groupby(key)
    out = pd.DataFrame({
        "rows": g.size(),
        "ad_spend": g["ad_spend"].sum(min_count=1),
        "revenue": g["revenue"].sum(min_count=1),
        "impressions": g["impressions"].sum(min_count=1),
        "clicks": g["clicks"].sum(min_count=1),
        "conversions": g["conversions"].sum(min_count=1),
    })
    with np.errstate(divide="ignore", invalid="ignore"):
        out["roas"] = (out["revenue"] / out["ad_spend"]).where(out["ad_spend"] > 0)
        out["cpa"] = (out["ad_spend"] / out["conversions"]).where(out["conversions"] > 0)
        out["ctr"] = (out["clicks"] / out["impressions"] * 100).where(out["impressions"] > 0)
        out["conv_rate"] = (out["conversions"] / out["clicks"] * 100).where(out["clicks"] > 0)
    return out


def clean(v):
    if v is None:
        return None
    if isinstance(v, (float, np.floating)):
        return None if not np.isfinite(v) else float(v)
    if isinstance(v, np.integer):
        return int(v)
    return v
