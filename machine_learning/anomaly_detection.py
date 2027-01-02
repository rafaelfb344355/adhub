"""Detecção de anomalias em receita, investimento, ROAS, CPA e CTR.

Método principal (univariado, explicável): para cada período, o valor
"esperado" é a mediana dos 8 períodos ANTERIORES (sem olhar o futuro). O
desvio é medido em escala robusta (MAD), menos sensível a outliers que o
desvio padrão: z = 0,6745 * (valor - mediana) / MAD. |z| >= 3,5 vira alerta.

Segunda opinião (multivariada): Isolation Forest sobre o vetor das cinco
métricas de cada período do total da conta. Quando concorda com o alerta, o
alerta é marcado como "confirmado por dois métodos".

Granularidade: diária quando há volume por dia (mediana de 20+ registros/dia e
60+ dias); senão semanal, porque poucos registros por dia geram ruído que
seria confundido com anomalia. Semanas incompletas nas pontas são ignoradas.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
# Importadas no carregamento do módulo (não dentro das funções): importar a mesma biblioteca
# em duas requisições simultâneas causa deadlock de importação no Python.
from sklearn.ensemble import IsolationForest

from machine_learning.common import clean, pt

WINDOW = 8
Z_THRESHOLD = 3.5
# Volume mínimo no período para avaliar razões. Com poucas conversões (ex.: 3 num dia), o CPA e o
# ROAS variam muito por acaso e virariam falsos alarmes. Abaixo disso, o período não é avaliado.
MIN_CONVERSIONS = 20
MIN_CLICKS = 100
DAILY_MIN_ROWS = 20
DAILY_MIN_DAYS = 60
SEED = 42
METRICS = {
    # métrica: (rótulo, sentido ruim: "down" queda é ruim, "up" alta é ruim, None neutro)
    "revenue": ("Receita", "down"),
    "ad_spend": ("Investimento", None),
    "roas": ("ROAS", "down"),
    "cpa": ("CPA", "up"),
    "ctr": ("CTR", "down"),
}


def _aggregate(df: pd.DataFrame, freq: str) -> pd.DataFrame:
    key = df["date"].dt.to_period(freq)
    g = df.groupby(key)
    out = pd.DataFrame({
        "ad_spend": g["ad_spend"].sum(min_count=1), "revenue": g["revenue"].sum(min_count=1),
        "clicks": g["clicks"].sum(min_count=1), "impressions": g["impressions"].sum(min_count=1),
        "conversions": g["conversions"].sum(min_count=1), "days": g["date"].nunique(),
    })
    with np.errstate(divide="ignore", invalid="ignore"):
        out["roas"] = (out["revenue"] / out["ad_spend"]).where(out["ad_spend"] > 0)
        out["cpa"] = (out["ad_spend"] / out["conversions"]).where(out["conversions"] > 0)
        out["ctr"] = (out["clicks"] / out["impressions"] * 100).where(out["impressions"] > 0)
    return out


def choose_granularity(df: pd.DataFrame) -> str:
    per_day = df.groupby("date").size()
    return "D" if len(per_day) >= DAILY_MIN_DAYS and per_day.median() >= DAILY_MIN_ROWS else "W"


def _complete_periods(series: pd.DataFrame, freq: str, first, last) -> pd.DataFrame:
    if freq == "D":
        return series
    keep = [p for p in series.index if p.start_time >= first.normalize() and p.end_time.normalize() <= last.normalize()]
    return series.loc[keep]


def _volume_ok(series: pd.DataFrame, metric: str) -> pd.Series:
    """Períodos com volume suficiente para que a métrica não seja dominada pelo acaso.

    O volume exigido é o ESPERADO (mediana dos períodos anteriores) ou o observado, o que for maior.
    Exigir só o observado escondia justamente o caso mais grave: quando o rastreamento quebra e as
    conversões despencam de 30 para 6 na semana, o período ficava fora da avaliação de ROAS e CPA.
    """
    ok = pd.Series(True, index=series.index)

    def enough(col: str, minimum: int) -> pd.Series:
        observed = series[col].fillna(0)
        expected = series[col].shift(1).rolling(WINDOW, min_periods=WINDOW).median().fillna(0)
        return np.maximum(observed, expected) >= minimum

    if metric in ("cpa", "roas") and series["conversions"].notna().any():
        ok &= enough("conversions", MIN_CONVERSIONS)
    if metric == "ctr" and series["clicks"].notna().any():
        ok &= enough("clicks", MIN_CLICKS)
    return ok


# Falha de medição (pixel, integração): a conversão some e o anúncio continua igual. Exigir cliques E CTR perto
# do normal separa esse caso do criativo cansado, em que a conversão também despenca, mas o CTR cai junto.
TRACKING_MAX_CONVERSIONS = 0.40        # conversões: no máximo 40% do esperado
TRACKING_MIN_TRAFFIC = 0.80            # cliques e CTR: pelo menos 80% do esperado
TRACKING_ACTION = ("As conversões despencaram, mas os cliques continuaram normais. Causa provável: falha no pixel ou na "
                   "integração. Confira o rastreamento antes de mexer na verba.")


def _tracking_breaks(series: pd.DataFrame) -> dict:
    """Períodos com cara de rastreamento quebrado: {período: números que sustentam a suspeita}."""
    exp = series[["conversions", "clicks", "ctr", "revenue"]].shift(1).rolling(WINDOW, min_periods=WINDOW).median()
    bad = ((exp["conversions"] >= MIN_CONVERSIONS)
           & (series["conversions"] <= exp["conversions"] * TRACKING_MAX_CONVERSIONS)
           & (series["clicks"] >= exp["clicks"] * TRACKING_MIN_TRAFFIC)
           & ((series["ctr"] >= exp["ctr"] * TRACKING_MIN_TRAFFIC) | exp["ctr"].isna()))
    return {p: {"conversions": clean(series.at[p, "conversions"]), "expected_conversions": clean(exp.at[p, "conversions"]),
                "clicks_change_pct": clean((series.at[p, "clicks"] / exp.at[p, "clicks"] - 1) * 100),
                "revenue_gap": clean(series.at[p, "revenue"] - exp.at[p, "revenue"])} for p in series.index[bad]}


# Datas fortes do varejo brasileiro (mês, dia inicial, dia final). Uma alta de receita ou de investimento
# nessas datas é esperada, não um defeito: o alerta continua aparecendo, mas avisa que o período é sazonal.
# Queda de receita, de ROAS ou alta de CPA não recebe a marca: a data não explica uma piora.
RETAIL_CALENDAR = (
    ("Dia das Mães", 5, 1, 14),
    ("Dia dos Namorados", 6, 1, 12),
    ("Dia dos Pais", 8, 1, 14),
    ("Dia das Crianças", 10, 1, 12),
    ("Black Friday", 11, 15, 30),
    ("Natal", 12, 1, 24),
)


def calendar_event(start, end) -> str | None:
    """Nome da data sazonal que cruza o período [start, end], se houver."""
    for name, month, d1, d2 in RETAIL_CALENDAR:
        ev_start, ev_end = pd.Timestamp(start.year, month, d1), pd.Timestamp(start.year, month, d2)
        if start <= ev_end and end >= ev_start:
            return name
    return None


def robust_scores(values: pd.Series, window: int = WINDOW) -> pd.DataFrame:
    """Esperado = mediana móvel dos `window` períodos anteriores; z robusto por MAD."""
    prev = values.shift(1)
    med = prev.rolling(window, min_periods=window).median()
    mad = prev.rolling(window, min_periods=window).apply(lambda w: np.median(np.abs(w - np.median(w))), raw=True)
    # Piso no MAD (5% da mediana) evita z infinito quando o histórico é quase constante.
    mad = np.maximum(mad, (med.abs() * 0.05) / 0.6745)
    z = 0.6745 * (values - med) / mad
    return pd.DataFrame({"value": values, "expected": med, "z": z})


def _isolation_flags(series: pd.DataFrame) -> set:
    X = series[list(METRICS)].dropna()
    if len(X) < WINDOW * 2:
        return set()
    Xs = (X - X.median()) / X.std().replace(0, 1)
    model = IsolationForest(n_estimators=200, contamination=0.05, random_state=SEED).fit(Xs)
    return set(X.index[model.predict(Xs) == -1])


ACTIONS = {
    ("revenue", "down"): "Verifique se alguma campanha relevante foi pausada, se houve problema no site ou no rastreamento de conversões, e compare com o investimento do mesmo período.",
    ("revenue", "up"): "Identifique quais campanhas puxaram a alta e avalie se o resultado é repetível antes de aumentar a verba.",
    ("ad_spend", "up"): "Confira orçamentos e lances: um pico de investimento sem alta proporcional de receita reduz o ROAS.",
    ("ad_spend", "down"): "Confira se houve campanhas pausadas, orçamento esgotado ou reprovação de anúncios.",
    ("roas", "down"): "Revise as campanhas com maior investimento no período; priorize cortar verba das que ficaram abaixo de 1x.",
    ("roas", "up"): "Descubra o que mudou (criativo, público, oferta) e teste escalar a verba aos poucos.",
    ("cpa", "up"): "Revise segmentação e lances das campanhas com maior gasto; um CPA alto persistente indica público ou oferta desalinhados.",
    ("cpa", "down"): "Aproveite o custo menor por conversão e teste aumentar o orçamento das campanhas responsáveis.",
    ("ctr", "down"): "Confira a frequência na plataforma: CTR em queda pode ser desgaste do criativo. Se for, renove os anúncios e o público.",
    ("ctr", "up"): "Identifique os anúncios com CTR maior e replique a abordagem nos demais.",
}


def _impact(metric: str, row: pd.Series, expected: float, actual: float) -> tuple[float | None, str]:
    """Impacto estimado em dinheiro (moeda do recorte, com sinal) e texto direcional."""
    diff = actual - expected
    if metric == "revenue":
        return diff, "receita " + ("abaixo" if diff < 0 else "acima") + " do esperado"
    if metric == "ad_spend":
        return diff, "investimento " + ("abaixo" if diff < 0 else "acima") + " do esperado"
    if metric == "roas" and pd.notna(row.ad_spend):
        return diff * row.ad_spend, ("receita " + ("a menos" if diff < 0 else "a mais")
                                     + " com o mesmo investimento, em relação ao ROAS esperado")
    if metric == "cpa" and pd.notna(row.conversions):
        return -diff * row.conversions, "custo " + ("a mais" if diff > 0 else "a menos") + " pelas mesmas conversões"
    if metric == "ctr" and pd.notna(row.impressions):
        return None, f"cerca de {pt(abs(diff) / 100 * row.impressions, 0)} cliques a {'menos' if diff < 0 else 'mais'} pelas mesmas impressões"
    return None, ""


def _period_label(p, freq: str) -> dict:
    if freq == "D":
        return {"start": p.start_time.date().isoformat(), "end": p.start_time.date().isoformat(),
                "label": p.start_time.strftime("%d/%m/%Y")}
    return {"start": p.start_time.date().isoformat(), "end": p.end_time.date().isoformat(),
            "label": f"semana de {p.start_time.strftime('%d/%m')} a {p.end_time.strftime('%d/%m/%Y')}"}


def detect(df: pd.DataFrame, by: str | None = "platform", limit: int | None = None) -> dict:
    """Detecta anomalias no total da conta e (opcional) em cada valor de `by`; com `limit`, só nos de maior investimento."""
    if df.empty:
        return {"status": "insufficient", "message": "Sem dados no recorte.", "alerts": []}
    freq = choose_granularity(df)
    first, last = df["date"].min(), df["date"].max()
    scopes, skipped = [("Total da conta", df)], 0
    if by and by in df and df[by].nunique() > 1:
        spend = df.groupby(by)["ad_spend"].sum()
        kept = spend.index if limit is None else spend.nlargest(limit).index
        skipped = len(spend) - len(kept)
        scopes += [(str(v), part) for v, part in df[df[by].isin(kept)].groupby(by)]

    alerts, evaluated = [], 0
    min_periods = WINDOW + 4
    total_series = _complete_periods(_aggregate(df, freq), freq, first, last)
    if len(total_series) < min_periods:
        unit = "dias" if freq == "D" else "semanas"
        return {"status": "insufficient", "granularity": freq, "alerts": [],
                "message": f"São necessárias pelo menos {min_periods} {unit} completas de histórico; há {len(total_series)}."}
    iso = _isolation_flags(total_series)

    for scope, part in scopes:
        if part["date"].nunique() <= WINDOW:          # sem 8 períodos anteriores não há valor esperado
            continue
        series = _complete_periods(_aggregate(part, freq), freq, first, last)
        breaks = _tracking_breaks(series)
        for metric, (label, bad_dir) in METRICS.items():
            sc = robust_scores(series[metric])
            eligible = _volume_ok(series, metric)
            sc.loc[~eligible, "z"] = np.nan
            evaluated += int((sc["expected"].notna() & eligible).sum())
            hits = sc[(sc["z"].abs() >= Z_THRESHOLD) & sc["expected"].notna() & sc["value"].notna()]
            for period, h in hits.iterrows():
                direction = "up" if h.z > 0 else "down"
                change = (h.value / h.expected - 1) * 100 if h.expected else None
                impact, impact_text = _impact(metric, series.loc[period], h.expected, h.value)
                negative = bad_dir is not None and direction == bad_dir
                seasonal = metric in ("revenue", "ad_spend") and direction == "up"
                event = calendar_event(period.start_time.normalize(), period.end_time.normalize()) if seasonal else None
                tracking = breaks.get(period) if negative and metric in ("revenue", "roas", "cpa") else None
                action = TRACKING_ACTION if tracking else ACTIONS[(metric, direction)]
                if event:
                    action = (f"Período de {event}: alta sazonal esperada. Compare com o mesmo evento do ano anterior "
                              "antes de tratar como anomalia. " + action)
                alerts.append({
                    "scope": scope, "metric": metric, "metric_label": label,
                    "period": _period_label(period, freq),
                    "value": clean(h.value), "expected": clean(h.expected), "change_pct": clean(change),
                    "z": clean(h.z), "direction": direction,
                    "kind": "pico" if direction == "up" else "queda",
                    "severity": "alta" if abs(h.z) >= 6 else "média",
                    "is_negative": negative,
                    "impact": clean(impact), "impact_text": impact_text,
                    "action": action, "calendar_event": event, "tracking": tracking,
                    "confirmed": scope == "Total da conta" and period in iso,
                })
    alerts.sort(key=lambda a: (a["period"]["start"], abs(a["z"] or 0)), reverse=True)
    return {
        "status": "ok", "granularity": "diária" if freq == "D" else "semanal", "skipped": skipped,
        "method": f"Mediana dos {WINDOW} períodos anteriores e desvio robusto (MAD); alerta quando |z| ≥ {pt(Z_THRESHOLD, 1)}. "
                  f"CPA e ROAS só são avaliados em períodos com {MIN_CONVERSIONS}+ conversões (observadas ou esperadas), "
                  f"e o CTR com {MIN_CLICKS}+ cliques. Altas de receita ou investimento em datas fortes do varejo são marcadas como sazonais. "
                  "Isolation Forest como segunda opinião no total da conta.",
        "periods": int(len(total_series)), "evaluated_points": evaluated,
        "alerts": alerts,
        "counts": {"total": len(alerts), "negative": sum(a["is_negative"] for a in alerts)},
    }
