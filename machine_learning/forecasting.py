"""Previsão mensal de receita, investimento e ROAS (statsmodels, suavização exponencial).

Escolha do modelo por série:
- candidatos: só nível (ETS A,N,N) e tendência amortecida (ETS A,Ad,N);
- com 24+ meses entra também sazonalidade anual (ETS A,Ad,A);
- vence o menor AICc. Intervalos de confiança vêm do próprio modelo (80% e 95%).

Validação: backtest retendo os últimos meses (até 3), comparando o erro (MAPE)
do modelo com o de uma previsão ingênua (repetir a média dos meses de treino).
Meses parciais nas pontas da série são descartados para não parecer queda.
"""
from __future__ import annotations

import calendar
import warnings

import numpy as np
import pandas as pd
# Importadas no carregamento do módulo (não dentro das funções): importar a mesma biblioteca
# em duas requisições simultâneas causa deadlock de importação no Python.
from statsmodels.tsa.exponential_smoothing.ets import ETSModel

from machine_learning.common import pt

MIN_MONTHS = 6
SEASONAL_MONTHS = 24
HORIZON = 3
PARTIAL_TOLERANCE_DAYS = 3
STABLE_PCT = 3.0


def monthly_series(df: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Agrega por mês e remove meses incompletos nas pontas. Devolve (série, avisos)."""
    notes: list[str] = []
    if df.empty:
        return pd.DataFrame(), notes
    first, last = df["date"].min(), df["date"].max()
    m = df.groupby(df["date"].dt.to_period("M")).agg(
        ad_spend=("ad_spend", lambda s: s.sum(min_count=1)),
        revenue=("revenue", lambda s: s.sum(min_count=1)))
    # ROAS mensal só com linhas que têm receita e investimento
    pair = df[df["revenue"].notna() & df["ad_spend"].notna()]
    pm = pair.groupby(pair["date"].dt.to_period("M")).agg(r=("revenue", "sum"), s=("ad_spend", "sum"))
    m["roas"] = (pm["r"] / pm["s"]).where(pm["s"] > 0)
    m = m.reindex(pd.period_range(m.index.min(), m.index.max(), freq="M"))

    if first.day > 1 + PARTIAL_TOLERANCE_DAYS and len(m) > 1:
        notes.append(f"O primeiro mês ({first.strftime('%m/%Y')}) está incompleto e ficou fora do modelo.")
        m = m.iloc[1:]
    days_in_last = calendar.monthrange(last.year, last.month)[1]
    if last.day < days_in_last - PARTIAL_TOLERANCE_DAYS and len(m) > 1:
        notes.append(f"O último mês ({last.strftime('%m/%Y')}) está incompleto e ficou fora do modelo.")
        m = m.iloc[:-1]
    return m, notes


def _fit_candidates(y: pd.Series):
    specs = [("nível", dict(error="add", trend=None)),
             ("tendência amortecida", dict(error="add", trend="add", damped_trend=True))]
    if len(y) >= SEASONAL_MONTHS:
        specs.append(("tendência amortecida + sazonalidade anual",
                      dict(error="add", trend="add", damped_trend=True, seasonal="add", seasonal_periods=12)))
    fitted = []
    for name, kw in specs:
        if kw.get("trend") and len(y) < 8:
            continue
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                res = ETSModel(y, **kw).fit(disp=False, maxiter=2000)
            if np.isfinite(res.aicc):
                fitted.append((res.aicc, name, kw, res))
        except Exception:  # alguns candidatos não convergem em séries curtas
            continue
    if not fitted:
        raise ValueError("Nenhum modelo convergiu.")
    fitted.sort(key=lambda t: t[0])
    return fitted[0]


def _mape(actual, pred) -> float | None:
    a, p = np.asarray(actual, float), np.asarray(pred, float)
    mask = np.isfinite(a) & np.isfinite(p) & (a != 0)
    return float(np.mean(np.abs((a[mask] - p[mask]) / a[mask])) * 100) if mask.any() else None


def _backtest(y: pd.Series) -> dict | None:
    hold = min(HORIZON, len(y) - MIN_MONTHS)
    if hold < 1:
        return None
    train, test = y.iloc[:-hold], y.iloc[-hold:]
    try:
        _, name, _, res = _fit_candidates(train)
        pred = np.asarray(res.forecast(hold))
    except ValueError:
        return None
    naive = np.repeat(train.mean(), hold)
    return {"months": hold, "model": name, "mape": _mape(test.values, pred),
            "naive_mape": _mape(test.values, naive)}


def forecast_series(y: pd.Series, horizon: int = HORIZON, non_negative: bool = True) -> dict:
    y = y.astype(float)
    if y.isna().any():
        y = y.interpolate(limit_direction="both")
    _, name, _, res = _fit_candidates(y)
    pred = res.get_prediction(start=len(y), end=len(y) + horizon - 1)
    f80 = pred.summary_frame(alpha=0.20)
    f95 = pred.summary_frame(alpha=0.05)
    clip = (lambda v: max(0.0, float(v))) if non_negative else float
    future = pd.period_range(y.index[-1] + 1, periods=horizon, freq="M")
    points = [{"month": str(p), "value": clip(f80["mean"].iloc[i]),
               "lo80": clip(f80["pi_lower"].iloc[i]), "hi80": clip(f80["pi_upper"].iloc[i]),
               "lo95": clip(f95["pi_lower"].iloc[i]), "hi95": clip(f95["pi_upper"].iloc[i])}
              for i, p in enumerate(future)]
    recent = float(y.iloc[-3:].mean())
    ahead = float(np.mean([p["value"] for p in points]))
    change = (ahead / recent - 1) * 100 if recent else None
    if name == "nível":
        trend = "sem tendência"  # o modelo vencedor não estima inclinação
    else:
        trend = "estável" if change is None or abs(change) < STABLE_PCT else ("alta" if change > 0 else "queda")
    width = np.mean([(p["hi80"] - p["lo80"]) / p["value"] * 100 for p in points if p["value"]]) if ahead else None
    return {"model": name, "points": points, "trend": trend, "change_vs_last3_pct": change,
            "interval80_width_pct": float(width) if width is not None else None,
            "backtest": _backtest(y)}


def forecast(df: pd.DataFrame, horizon: int = HORIZON) -> dict:
    """Previsão das três séries. Nunca lança: falta de dados vira status + explicação."""
    m, notes = monthly_series(df)
    months = len(m)
    base = {"horizon": horizon, "history_months": months, "notes": notes,
            "history": [{"month": str(p), "revenue": _f(r.revenue), "ad_spend": _f(r.ad_spend), "roas": _f(r.roas)}
                        for p, r in m.iterrows()] if months else []}
    if months < MIN_MONTHS:
        return {**base, "status": "insufficient",
                "message": f"São necessários pelo menos {MIN_MONTHS} meses completos para prever; há {months}."}
    if months < SEASONAL_MONTHS:
        notes.append(f"Com {months} meses de histórico não é possível estimar sazonalidade anual; "
                     "a previsão considera só nível e tendência.")
    series = {}
    for key in ("revenue", "ad_spend", "roas"):
        y = m[key]
        if y.notna().sum() < MIN_MONTHS:
            series[key] = {"status": "insufficient"}
            continue
        try:
            series[key] = {"status": "ok", **forecast_series(y, horizon)}
        except ValueError:
            series[key] = {"status": "failed"}
    base["series"] = series
    base["status"] = "ok" if all(s.get("status") == "ok" for s in series.values()) else "partial"
    base["explanation"] = _explain(series)
    return base


def _f(v):
    return None if v is None or (isinstance(v, float) and np.isnan(v)) else float(v)


LABELS = {"revenue": "Receita", "ad_spend": "Investimento", "roas": "ROAS"}


def _explain(series: dict) -> list[str]:
    out = []
    for key, s in series.items():
        if s.get("status") != "ok":
            continue
        ch = s["change_vs_last3_pct"]
        if s["trend"] == "sem tendência":
            txt = (f"{LABELS[key]}: o histórico não mostra tendência consistente; a projeção segue o nível "
                   "recente estimado pelo modelo")
        else:
            txt = {"estável": f"{LABELS[key]} deve ficar estável", "alta": f"{LABELS[key]} tende a subir",
                   "queda": f"{LABELS[key]} tende a cair"}[s["trend"]]
        if ch is not None and abs(ch) >= STABLE_PCT:
            txt += f" ({pt(abs(ch))}% {'acima' if ch > 0 else 'abaixo'} da média dos últimos 3 meses)"
        bt = s.get("backtest")
        if bt and bt["mape"] is not None:
            txt += f". No teste com os últimos {bt['months']} meses, o erro médio foi de {pt(bt['mape'])}%"
            if bt["naive_mape"] is not None:
                diff = bt["naive_mape"] - bt["mape"]
                verdict = ("melhor que" if diff > 0.5 else "equivalente a" if diff >= -0.5 else "pior que")
                txt += f", {verdict} simplesmente repetir a média histórica ({pt(bt['naive_mape'])}%)"
        out.append(txt + ".")
    return out
