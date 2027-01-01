"""Dimensões de análise e a definição de "campanha".

Quando o arquivo tem nome de campanha, ele identifica a campanha (junto com a
plataforma, pois nomes se repetem entre plataformas). Quando não tem, como no
dataset de exemplo, a campanha é a combinação plataforma / tipo / setor / país.
Essa regra é exposta na interface para não parecer que existe um ID real.
"""
from __future__ import annotations

import pandas as pd

from services.data_processing import NOT_INFORMED

DIMENSIONS = {
    "platform": "Plataforma",
    "campaign_type": "Tipo de campanha",
    "country": "País",
    "industry": "Setor",
    "campaign": "Campanha",
}
BASE_DIMENSIONS = ("platform", "campaign_type", "country", "industry")
SEP = " / "

CAMPAIGN_RULE_COMBINATION = ("Sem nome de campanha nos dados: cada campanha é a combinação "
                             "plataforma / tipo / país / setor.")
CAMPAIGN_RULE_NAMED = "Campanhas identificadas pelo nome informado no arquivo, junto com a plataforma."


class DimensionError(ValueError):
    pass


def validate_dimension(name: str) -> str:
    if name not in DIMENSIONS:
        raise DimensionError(f"Dimensão inválida: {name}. Use: {', '.join(DIMENSIONS)}.")
    return name


def add_campaign_key(df: pd.DataFrame) -> tuple[pd.DataFrame, str]:
    """Adiciona a coluna 'campaign' e devolve a regra usada (texto para a interface)."""
    df = df.copy()
    if df.empty:
        df["campaign"] = pd.Series(dtype="object")
        return df, CAMPAIGN_RULE_COMBINATION
    first, *others = (df[c].astype(str) for c in BASE_DIMENSIONS)
    combo = first.str.cat(others, sep=SEP)
    named = df["campaign_name"].notna() & (df["campaign_name"].astype(str) != NOT_INFORMED)
    df["campaign"] = combo
    if named.any():
        df.loc[named, "campaign"] = df.loc[named, "campaign_name"].astype(str) + " (" + df.loc[named, "platform"] + ")"
        rule = CAMPAIGN_RULE_NAMED if named.all() else (
            CAMPAIGN_RULE_NAMED + " Registros sem nome usam a combinação plataforma / tipo / país / setor.")
        return df, rule
    return df, CAMPAIGN_RULE_COMBINATION


def prepare(df: pd.DataFrame, dims) -> tuple[pd.DataFrame, str | None]:
    if "campaign" in dims:
        return add_campaign_key(df)
    return df, None
