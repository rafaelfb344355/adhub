"""Previsão diária para 7, 15, 30, 60 ou 90 dias: investimento, receita, conversões e novos clientes.

Para cada série, três modelos concorrem e um modelo de referência simples serve de régua:
- Referência: "mesmo dia da semana passada" (sazonal ingênuo). Nenhum modelo vale a pena se
  não for melhor que isso.
- ETS (statsmodels): tendência amortecida + sazonalidade semanal (Holt-Winters aditivo).
- Regressão Ridge (scikit-learn) com calendário: tendência, dia da semana e, com 1 ano ou mais,
  mês. Para receita e conversões entra também o investimento do dia: no futuro, o investimento
  usado é o previsto (nunca o realizado, para não haver vazamento).
- Gradient Boosting (scikit-learn) com as mesmas variáveis; não extrapola tendência, então só
  vence quando o padrão é estável.

Validação: backtest com origem móvel (até 3 cortes no tempo); cada corte treina só com o
passado e prevê os `h` dias seguintes. Métricas: MAE, RMSE, MAPE (dias com valor > 0) e erro
do total do período. Vence o menor MAE; se nenhum bater a referência, a própria referência é
usada e isso é dito.

Intervalos: aproximados (80%), a partir dos erros do backtest. Não são garantia de resultado.
Dias sem registro dentro do histórico contam como zero (sem veiculação naquele dia).
"""
from __future__ import annotations

import warnings
from datetime import datetime, timezone

import numpy as np
import pandas as pd
# Importados no carregamento do módulo (evita deadlock de importação em requisições simultâneas).
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.linear_model import Ridge
from statsmodels.tsa.holtwinters import ExponentialSmoothing

from machine_learning.common import clean, plural, pt
from services.metrics import MIN_COST_COVERAGE, share_text, symbol

HORIZONS = (7, 15, 30, 60, 90)
MIN_DAYS = 56                 # 8 semanas: mínimo para estimar o padrão semanal com segurança
MAX_FOLDS = 3
Z80 = 1.2816
STABLE_PCT = 3.0
WEEKDAYS = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]
TARGETS = {"ad_spend": "Investimento", "revenue": "Receita", "conversions": "Conversões", "new_customers": "Novos clientes"}
SPEND_DRIVEN = ("revenue", "conversions", "new_customers")
MODEL_LABELS = {"seasonal_naive": "Referência: mesmo dia da semana anterior",
                "ets": "ETS (Holt-Winters, tendência amortecida + semana)",
                "ridge": "Regressão Ridge (calendário" + " + investimento)",
                "gbr": "Gradient Boosting (calendário)"}


def min_history(horizon: int) -> int:
    return max(MIN_DAYS, 2 * horizon)


def daily_series(df: pd.DataFrame) -> pd.DataFrame:
    """Totais por dia, com os dias sem registro preenchidos com zero dentro do intervalo."""
    cols = [c for c in ("ad_spend", "revenue", "conversions", "new_customers", "cogs", "other_costs") if c in df]
    d = df.groupby(df["date"].dt.normalize())[cols].sum(min_count=1)
    idx = pd.date_range(d.index.min(), d.index.max(), freq="D")
    present = {c: df[c].notna().any() for c in cols}
    d = d.reindex(idx)
    for c in cols:
        d[c] = d[c].fillna(0.0) if present[c] else np.nan
    for c in {"cogs", "other_costs"} & set(cols):       # receita das linhas que trazem o custo: a base certa da proporção
        known = df[df[c].notna()]
        d[f"revenue_with_{c}"] = known.groupby(known["date"].dt.normalize())["revenue"].sum().reindex(idx).fillna(0.0)
    return d


# --------------------------------------------------------------------------- modelos

def _features(index: pd.DatetimeIndex, start: pd.Timestamp, with_month: bool, spend=None) -> pd.DataFrame:
    X = pd.DataFrame(index=index)
    X["tendencia"] = (index - start).days.astype(float)
    for k in range(1, 7):
        X[f"dia_{k}"] = (index.day_of_week == k).astype(float)
    if with_month:
        for m in range(2, 13):
            X[f"mes_{m}"] = (index.month == m).astype(float)
    if spend is not None:
        X["investimento"] = np.asarray(spend, dtype=float)
    return X


def _fit_predict(name: str, y: pd.Series, h: int, spend_hist=None, spend_future=None) -> tuple[np.ndarray, dict]:
    """Treina `name` em y e prevê h dias. Devolve (previsão, informações para explicar o modelo)."""
    future = pd.date_range(y.index[-1] + pd.Timedelta(days=1), periods=h, freq="D")
    if name == "seasonal_naive":
        last_week = y.iloc[-7:].to_numpy()
        return np.resize(last_week, h).astype(float), {}
    if name == "ets":
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            res = ExponentialSmoothing(y.to_numpy(dtype=float), trend="add", damped_trend=True, seasonal="add",
                                       seasonal_periods=7, initialization_method="estimated").fit()
        return np.asarray(res.forecast(h), dtype=float), {}
    with_month = len(y) >= 365
    use_spend = spend_hist is not None
    X = _features(y.index, y.index[0], with_month, spend_hist if use_spend else None)
    Xf = _features(future, y.index[0], with_month, spend_future if use_spend else None)
    if name == "ridge":
        model = Ridge(alpha=1.0).fit(X, y.to_numpy(dtype=float))
        coefs = dict(zip(X.columns, model.coef_))
        return model.predict(Xf), {"coefs": coefs}
    if name == "gbr":
        Xg, Xfg = X.drop(columns=["tendencia"]), Xf.drop(columns=["tendencia"])
        model = GradientBoostingRegressor(n_estimators=150, max_depth=3, learning_rate=0.05, random_state=42)
        model.fit(Xg, y.to_numpy(dtype=float))
        return model.predict(Xfg), {"importances": dict(zip(Xg.columns, model.feature_importances_))}
    raise ValueError(name)


def _errors(actual: np.ndarray, pred: np.ndarray) -> dict:
    err = pred - actual
    pos = actual > 0
    total = actual.sum()
    return {"mae": float(np.mean(np.abs(err))), "rmse": float(np.sqrt(np.mean(err ** 2))),
            "mape": float(np.mean(np.abs(err[pos] / actual[pos])) * 100) if pos.any() else None,
            "total_error_pct": float(abs(pred.sum() - total) / total * 100) if total > 0 else None}


def _backtest(y: pd.Series, h: int, models: list[str], spend: pd.Series | None) -> dict:
    """Origem móvel: cortes em n-h, n-2h... mantendo pelo menos MIN_DAYS de treino."""
    n = len(y)
    cuts = [n - h * k for k in range(1, MAX_FOLDS + 1) if n - h * k >= MIN_DAYS]
    out = {m: {"preds": [], "actuals": [], "fold_totals": []} for m in models}
    for cut in cuts:
        train, test = y.iloc[:cut], y.iloc[cut:cut + h].to_numpy(dtype=float)
        sp_hist = sp_future = None
        if spend is not None:
            sp_hist = spend.iloc[:cut]
            sp_future, _ = _safe(lambda: _fit_predict("ets", sp_hist, len(test)))   # investimento previsto, não o real
            if sp_future is None:
                sp_future = np.resize(sp_hist.iloc[-7:].to_numpy(), len(test))
        for m in models:
            pred, _ = _safe(lambda: _fit_predict(m, train, len(test), sp_hist if m in ("ridge", "gbr") else None,
                                                 sp_future if m in ("ridge", "gbr") else None))
            if pred is None:
                continue
            pred = np.clip(pred, 0, None)
            out[m]["preds"].append(pred)
            out[m]["actuals"].append(test)
            out[m]["fold_totals"].append((pred.sum(), test.sum()))
    result = {}
    for m, v in out.items():
        if not v["preds"]:
            continue
        p, a = np.concatenate(v["preds"]), np.concatenate(v["actuals"])
        result[m] = {**_errors(a, p), "residuals": a - p, "folds": len(v["preds"])}
    return {"folds": len(cuts), "models": result}


def _safe(fn):
    try:
        return fn()
    except Exception:   # um candidato que não converge não derruba a previsão
        return None, None


# --------------------------------------------------------------------------- explicação

def _weekday_profile(y: pd.Series) -> tuple[str, str, float] | None:
    recent = y.iloc[-84:]
    means = recent.groupby(recent.index.day_of_week).mean()
    if len(means) < 7 or means.mean() <= 0:
        return None
    rel = means / means.mean() - 1
    return WEEKDAYS[int(rel.idxmax())], WEEKDAYS[int(rel.idxmin())], float((rel.max() - rel.min()) * 100)


def _factors(key: str, y: pd.Series, model: str, info: dict, unit: str) -> list[str]:
    out = []
    last28, prev28 = y.iloc[-28:].sum(), y.iloc[-56:-28].sum()
    if prev28 > 0:
        ch = (last28 / prev28 - 1) * 100
        out.append(f"Últimos 28 dias {pt(abs(ch), 1)}% {'acima' if ch >= 0 else 'abaixo'} dos 28 anteriores.")
    wp = _weekday_profile(y)
    if wp and wp[2] >= 10:
        out.append(f"Padrão semanal: {wp[0]} costuma ser o dia mais forte e {wp[1]} o mais fraco "
                   f"(diferença de {pt(wp[2], 0)}% sobre a média).")
    if model == "ridge":
        coefs = info.get("coefs", {})
        if "investimento" in coefs and key in SPEND_DRIVEN:
            c = coefs["investimento"]
            label = {"revenue": "de receita", "conversions": "conversões", "new_customers": "novos clientes"}[key]
            out.append(f"Cada {symbol(unit)} 1 a mais de investimento diário esteve associado a {f'{symbol(unit)} ' if key == 'revenue' else ''}{pt(c, 2)} {label} "
                       "no mesmo dia (associação histórica, não causalidade comprovada).")
        if "tendencia" in coefs:
            t = coefs["tendencia"] * 30
            out.append(f"Tendência estimada: o valor diário {'sobe' if t >= 0 else 'cai'} "
                       f"{symbol(unit) + ' ' if key in ('ad_spend', 'revenue') else ''}{pt(abs(t), 2)} por mês, descontado o efeito do investimento e do calendário.")
    elif model == "gbr":
        imp = sorted(info.get("importances", {}).items(), key=lambda t: -t[1])[:3]
        names = {"investimento": "investimento do dia"}
        nice = [names.get(k, k.replace("dia_", "dia da semana ").replace("mes_", "mês ")) for k, _ in imp]
        out.append("Variáveis mais usadas pelo modelo: " + ", ".join(nice) + ".")
    elif model == "seasonal_naive":
        out.append("Nenhum modelo superou a referência simples no backtest; a previsão repete o padrão da última semana.")
    return out


# --------------------------------------------------------------------------- previsão de uma série

def forecast_series(key: str, y: pd.Series, h: int, spend_hist: pd.Series | None, spend_future: np.ndarray | None,
                    unit: str) -> dict:
    models = ["seasonal_naive", "ets", "ridge", "gbr"]
    spend_for_model = spend_hist if key in SPEND_DRIVEN else None
    bt = _backtest(y, h, models, spend_for_model)
    scored = bt["models"]
    if "seasonal_naive" not in scored:
        return {"status": "failed", "message": "Não foi possível validar os modelos."}
    base = scored["seasonal_naive"]
    best = min(scored, key=lambda m: scored[m]["mae"])
    if scored[best]["mae"] >= base["mae"]:
        best = "seasonal_naive"
    pred, info = _safe(lambda: _fit_predict(best, y, h, spend_for_model if best in ("ridge", "gbr") else None,
                                            spend_future if best in ("ridge", "gbr") and key in SPEND_DRIVEN else None))
    if pred is None:
        best = "seasonal_naive"
        pred, info = _fit_predict(best, y, h)
    pred = np.clip(pred, 0, None)
    res = scored[best]["residuals"]
    q_lo, q_hi = (np.quantile(res, 0.10), np.quantile(res, 0.90)) if len(res) >= 10 else (-np.std(res) * Z80, np.std(res) * Z80)
    future = pd.date_range(y.index[-1] + pd.Timedelta(days=1), periods=h, freq="D")
    total = float(pred.sum())
    # Meia-largura do intervalo do total: o maior entre o erro diário acumulado (supondo independência,
    # que subestima) e o erro médio do total observado no backtest (o que de fato aconteceu).
    hist_err = scored[best].get("total_error_pct") or 0.0
    half = max(Z80 * float(np.std(res) * np.sqrt(h)), hist_err / 100 * total)
    previous = float(y.iloc[-h:].sum())
    change = (total / previous - 1) * 100 if previous > 0 else None
    trend = "estável" if change is None or abs(change) < STABLE_PCT else ("alta" if change > 0 else "queda")
    validation = {m: {k: clean(v[k]) for k in ("mae", "rmse", "mape", "total_error_pct")} | {"label": MODEL_LABELS[m]}
                  for m, v in scored.items()}
    gain = (1 - scored[best]["mae"] / base["mae"]) * 100 if base["mae"] > 0 else None
    return {
        "status": "ok", "label": TARGETS[key], "model": best, "model_label": MODEL_LABELS[best],
        "total": clean(total), "low": clean(max(0.0, total - half)), "high": clean(total + half),
        "previous_period": clean(previous), "change_pct": clean(change), "trend": trend,
        "daily": [{"date": d.date().isoformat(), "value": clean(v), "low": clean(max(0.0, v + q_lo)), "high": clean(max(0.0, v + q_hi))}
                  for d, v in zip(future, pred)],
        "validation": {"folds": bt["folds"], "chosen": best, "models": validation,
                       "gain_vs_baseline_pct": clean(gain),
                       "beats_baseline": best != "seasonal_naive"},
        "factors": _factors(key, y, best, info or {}, unit),
    }


def _reliability(v: dict) -> str:
    err = v.get("total_error_pct")
    if err is None:
        return "indefinida"
    return "alta" if err <= 10 else "média" if err <= 25 else "baixa"


# --------------------------------------------------------------------------- ponto de entrada

def forecast(df: pd.DataFrame, horizon: int, currency: str) -> dict:
    """Nunca lança: falta de dados vira status + explicação."""
    if horizon not in HORIZONS:
        raise ValueError("Horizonte inválido.")
    generated = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if df.empty:
        return {"status": "insufficient", "horizon": horizon, "generated_at": generated,
                "message": "Sem dados no recorte."}
    d = daily_series(df)
    need = min_history(horizon)
    base = {"horizon": horizon, "history_days": len(d), "first_date": d.index[0].date().isoformat(),
            "last_date": d.index[-1].date().isoformat(), "generated_at": generated, "currency": currency,
            "history": [{"date": i.date().isoformat(), **{k: clean(d.at[i, k]) for k in TARGETS if k in d}}
                        for i in d.index[-max(90, horizon):]]}
    if len(d) < need:
        return {**base, "status": "insufficient",
                "message": f"Para prever {horizon} dias são necessários pelo menos {need} dias de histórico; há {len(d)}."}
    notes = []
    gaps = int((d["ad_spend"] == 0).sum())
    if gaps:
        notes.append(plural(gaps, "dia", "dias") + " sem investimento no histórico: cada um conta como zero (sem veiculação).")
    spend = d["ad_spend"]
    out = {}
    out["ad_spend"] = forecast_series("ad_spend", spend, horizon, None, None, currency)
    spend_future = np.asarray([p["value"] for p in out["ad_spend"].get("daily", [])], dtype=float) if out["ad_spend"]["status"] == "ok" else None
    for key in ("revenue", "conversions", "new_customers"):
        if key not in d or d[key].isna().all() or d[key].sum() <= 0:
            out[key] = {"status": "unavailable", "label": TARGETS[key],
                        "message": "O arquivo não trouxe esta coluna." if key not in d or d[key].isna().all()
                        else "Sem valores no histórico."}
            continue
        out[key] = forecast_series(key, d[key], horizon, spend, spend_future, currency)
    for k, v in out.items():
        if v.get("status") == "ok":
            v["reliability"] = _reliability(v["validation"]["models"][v["model"]])
    return {**base, "status": "ok", "targets": out, "derived": derived_metrics(out, d, horizon), "notes": notes,
            "method": ("Modelos escolhidos por backtest com origem móvel (até 3 cortes), comparados com a referência "
                       "'mesmo dia da semana anterior'. Intervalos aproximados de 80% calculados a partir dos erros do backtest.")}


def derived_metrics(out: dict, d: pd.DataFrame, h: int) -> dict:
    """Indicadores derivados dos totais previstos. Lucro só quando há custos no histórico."""
    def tot(k):
        v = out.get(k, {})
        return v.get("total") if v.get("status") == "ok" else None

    spend, rev, conv, newc = tot("ad_spend"), tot("revenue"), tot("conversions"), tot("new_customers")
    res = {"ad_spend": spend, "revenue": rev}
    if spend and rev is not None:
        res["roas"] = clean(rev / spend)
        res["media_result"] = clean(rev - spend)                     # receita − investimento em mídia
        res["media_roi_pct"] = clean((rev - spend) / spend * 100)    # ROI sobre a mídia (sem outros custos)
    if spend and conv:
        res["cpa"] = clean(spend / conv)
    if spend and newc:
        res["cac"] = clean(spend / newc)
    if rev and conv:
        res["avg_ticket"] = clean(rev / conv)
    recent = d.iloc[-90:]
    share = lambda c: recent[f"revenue_with_{c}"].sum() / recent["revenue"].sum() * 100 if c in d and recent["revenue"].sum() > 0 else 0.0
    covered = share("cogs")
    if rev is not None and covered >= MIN_COST_COVERAGE:
        cogs_ratio = recent["cogs"].sum() / recent["revenue_with_cogs"].sum()
        res["gross_profit"] = clean(rev * (1 - cogs_ratio))
        res["cogs_ratio_pct"] = clean(cogs_ratio * 100)
        if spend is not None:
            res["after_media"] = clean(rev * (1 - cogs_ratio) - spend)
        if share("other_costs") >= MIN_COST_COVERAGE:
            other_ratio = recent["other_costs"].sum() / recent["revenue_with_other_costs"].sum()
            res["net_result"] = clean(rev * (1 - cogs_ratio - other_ratio) - (spend or 0))
            res["other_costs_ratio_pct"] = clean(other_ratio * 100)
        res["profit_note"] = ("Lucro estimado aplicando à receita prevista a proporção de custos dos últimos 90 dias.")
    elif covered > 0:
        res["profit_note"] = (f"Só {share_text(covered)} da receita dos últimos 90 dias tem custo dos produtos. O lucro previsto aparece a partir "
                              f"de {MIN_COST_COVERAGE:.0f}%: importe o custo que falta.")
    else:
        res["profit_note"] = ("Sem custos de produtos no histórico: o AdHub mostra o resultado sobre a mídia "
                              "(receita − investimento), que não é lucro.")
    return res
