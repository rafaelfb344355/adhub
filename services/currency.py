"""Conversão para a moeda principal do workspace, com cotações informadas pelos usuários.

Regras:
- linhas na moeda principal entram como estão;
- linhas em outra moeda com cotação cadastrada são convertidas pela cotação vigente na
  data da linha (a mais recente com início <= data; antes da primeira, vale a primeira);
- linhas em moeda sem cotação ficam fora dos totais, com aviso;
- sem nenhuma linha conversível (ex.: tudo em USD, principal BRL e nenhuma cotação),
  mostra a moeda com mais investimento, sem converter, e avisa como converter.
Investimento, receita e custos são convertidos; contagens (cliques, conversões...) não mudam.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from database.repositories import RateRepository, WorkspaceRepository
from machine_learning.common import plural
from services import metrics
from services.numbers import parse_number

MONEY = ("ad_spend", "revenue", "cogs", "other_costs")
SUPPORTED = ("BRL", "USD", "EUR", "GBP", "ARS", "CLP", "COP", "MXN", "CAD", "AUD", "INR", "AED")


def _fmt(v: float) -> str:
    return f"{v:,.4f}".rstrip("0").rstrip(".").replace(",", "X").replace(".", ",").replace("X", ".")


def base_currency(workspace_id: int) -> str:
    ws = WorkspaceRepository.get(workspace_id)
    return (ws.base_currency if ws and ws.base_currency else "BRL")


def rates_signature(workspace_id: int) -> str:
    """Entra na impressão digital do cache de ML: mudar cotação ou moeda recalcula os modelos."""
    rates = [(r.currency, r.rate, r.valid_from.isoformat()) for r in RateRepository.list(workspace_id)]
    return f"{base_currency(workspace_id)}|{rates!r}"


def convert(df: pd.DataFrame, workspace_id: int) -> tuple[pd.DataFrame, str, bool, int, list[str]]:
    """Devolve (recorte convertido, moeda, moeda_assumida, linhas_excluídas, avisos)."""
    base = base_currency(workspace_id)
    if df.empty:
        return df, base, False, 0, []
    rates = {}
    for r in RateRepository.list(workspace_id):
        rates.setdefault(r.currency, []).append((pd.Timestamp(r.valid_from), r.rate))
    present = set(df["currency"].dropna().unique())
    convertible = {base} | (present & set(rates))
    keep = df["currency"].isin(convertible)
    if not keep.any():
        kept, cur, assumed, excluded = metrics.choose_currency(df)
        notes = [f"Os dados estão em {cur} e a moeda principal do workspace é {base}. Cadastre uma cotação "
                 f"{cur} → {base} em Workspaces para ver tudo em {base}."] if cur != base else []
        if excluded:
            notes.append(f"{plural(excluded, 'registro em outra moeda ficou', 'registros em outra moeda ficaram')} fora dos totais (sem cotação cadastrada).")
        return kept, cur, assumed, excluded, notes

    out = df[keep].copy()
    notes = []
    for cur in sorted(present & set(rates) - {base}):
        mask = out["currency"] == cur
        table = sorted(rates[cur])
        starts = np.array([t for t, _ in table], dtype="datetime64[ns]")
        values = np.array([v for _, v in table])
        idx = np.searchsorted(starts, out.loc[mask, "date"].to_numpy(dtype="datetime64[ns]"), side="right") - 1
        factor = values[np.clip(idx, 0, len(values) - 1)]
        for col in (c for c in MONEY if c in out):
            out.loc[mask, col] = out.loc[mask, col] * factor
        out.loc[mask, "currency"] = base
        last_date, last_rate = table[-1]
        notes.append(f"Valores em {cur} convertidos para {base} pelas cotações do workspace "
                     f"(mais recente: 1 {cur} = {_fmt(last_rate)} {base}, desde {last_date.strftime('%d/%m/%Y')}).")
        if (idx < 0).any():
            notes.append(f"Datas anteriores à primeira cotação de {cur} usam a primeira cotação cadastrada.")
    excluded = int((~keep).sum())
    if excluded:
        missing = ", ".join(sorted(present - convertible))
        notes.append(plural(excluded, f"registro em {missing} ficou", f"registros em {missing} ficaram") + " fora dos totais: cadastre a cotação em Workspaces.")
    return out, base, bool(out["currency_assumed"].any()), excluded, notes


class Invalid(ValueError):
    pass


def summary(workspace_id: int) -> dict:
    from sqlalchemy import select
    from database.connection import get_session
    from database.models import Dataset
    data_cur = sorted({c for (c,) in get_session().execute(
        select(Dataset.currency).where(Dataset.workspace_id == workspace_id).distinct()) if c})
    return {"base_currency": base_currency(workspace_id), "supported": list(SUPPORTED), "data_currencies": data_cur,
            "rates": [{"id": r.id, "currency": r.currency, "rate": r.rate, "valid_from": r.valid_from.isoformat(),
                       "note": r.note} for r in RateRepository.list(workspace_id)]}


def set_base(workspace_id: int, code: str) -> None:
    """Troca a moeda principal. As cotações foram dadas na moeda antiga (1 EUR = 6,50 BRL) e não valem
    para a nova: são apagadas, e as linhas em outra moeda saem dos totais até haver cotação nova."""
    code = (code or "").strip().upper()
    if code not in SUPPORTED:
        raise Invalid("Moeda não suportada.")
    if code != base_currency(workspace_id):
        RateRepository.delete_all(workspace_id)
    WorkspaceRepository.get(workspace_id).base_currency = code


def add_rate(workspace_id: int, user_id: int, currency: str, rate, valid_from: str, note: str | None) -> None:
    from datetime import date
    currency = (currency or "").strip().upper()
    if currency not in SUPPORTED:
        raise Invalid("Moeda não suportada.")
    if currency == base_currency(workspace_id):
        raise Invalid("Esta já é a moeda principal do workspace.")
    try:
        rate = parse_number(rate)
    except (ValueError, OverflowError):
        raise Invalid("Cotação inválida.")
    if not (0 < rate < 1_000_000):
        raise Invalid("A cotação precisa ser maior que zero.")
    try:
        start = date.fromisoformat(str(valid_from))
    except ValueError:
        raise Invalid("Data de início inválida (use AAAA-MM-DD).")
    RateRepository.upsert(workspace_id, currency, rate, start, (note or "").strip()[:120] or None, user_id)
