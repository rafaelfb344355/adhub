"""Classificação de campanhas em Escalar, Manter, Otimizar e Pausar.

Três camadas, sempre identificadas separadamente na interface:

1. Regras (decisão oficial). Limiares relativos à própria conta (percentis do
   recorte), mais um limite absoluto com significado econômico (ROAS < 1 =
   a receita não cobre o investimento). Transparente e auditável.

2. Modelo supervisionado (Random Forest) treinado com os rótulos das regras.
   NÃO existe uma base rotulada por especialistas; o modelo aprende a
   reproduzir as regras a partir das métricas. Serve para medir a consistência
   das regras (validação cruzada), mostrar a importância de cada métrica
   (permutation importance) e apontar casos de borda, em que o modelo
   discorda das regras. Quando houver rótulos reais (correções de usuários),
   o mesmo pipeline passa a aprender com eles.

3. Confiança da classe (bootstrap). Os limites dependem das semanas observadas. Sorteando as
   semanas com reposição e reaplicando as regras, mede-se em quantas simulações a campanha
   fica na mesma classe. Perto de 100% a decisão é firme; abaixo de CONFIDENT é caso de
   borda. Não exige rótulos nem muitas campanhas.

Campanhas com pouca evidência (investimento abaixo do percentil 10 ou menos de
3 conversões) ficam como "Sem dados suficientes" em vez de receberem rótulo. Com menos de
uma semana no filtro nenhuma recebe: as vendas de um dia mudam a classe por acaso.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
# Importadas no carregamento do módulo (não dentro das funções): importar a mesma biblioteca
# em duas requisições simultâneas causa deadlock de importação no Python.
from sklearn.ensemble import RandomForestClassifier
from sklearn.inspection import permutation_importance
from sklearn.metrics import accuracy_score, f1_score
from sklearn.model_selection import StratifiedKFold, cross_val_predict

from machine_learning.common import clean, entity_features, plural, pt
from services.metrics import symbol

CLASSES = ["Escalar", "Manter", "Otimizar", "Pausar"]
NOT_ENOUGH = "Sem dados suficientes"
MIN_CONVERSIONS = 3
MIN_DAYS = 7
MIN_FOR_ML = 40
MIN_PER_CLASS = 5
SEED = 42
DRAWS = 400
MIN_WEEKS = 8
CONFIDENT = 0.70
ML_FEATURES = {"log_spend": "Investimento", "roas": "ROAS", "log_cpa": "CPA", "ctr": "CTR",
               "conv_rate": "Taxa de conversão", "log_conversions": "Conversões"}


def thresholds(feats: pd.DataFrame) -> dict:
    q = lambda col, p: float(feats[col].quantile(p))
    return {
        "roas_p20": q("roas", .20), "roas_p40": q("roas", .40), "roas_p75": q("roas", .75),
        "cpa_p50": q("cpa", .50), "cpa_p80": q("cpa", .80),
        "ctr_p25": q("ctr", .25), "conv_p25": q("conversions", .25),
    }


def rule_label(r: pd.Series, t: dict, cur: str = "") -> tuple[str, list[str]]:
    """Devolve (classe, fatores). Fatores explicam a decisão em linguagem simples."""
    f = []
    if r.roas < 1:
        return "Pausar", [f"ROAS de {pt(r.roas, 2)}x: a receita não cobre o investimento"]
    if r.roas <= t["roas_p20"] and r.cpa >= t["cpa_p80"]:
        return "Pausar", [f"ROAS de {pt(r.roas, 2)}x, entre os 20% menores da conta",
                          f"CPA de {cur}{pt(r.cpa, 2)}, entre os 20% maiores"]
    if r.roas >= t["roas_p75"] and r.cpa <= t["cpa_p50"] and r.conversions >= t["conv_p25"]:
        return "Escalar", [f"ROAS de {pt(r.roas, 2)}x, entre os 25% maiores da conta",
                           f"CPA de {cur}{pt(r.cpa, 2)}, abaixo da mediana ({cur}{pt(t['cpa_p50'], 2)})",
                           f"{pt(r.conversions, 0)} conversões: volume suficiente para confiar no resultado"]
    if r.roas <= t["roas_p40"]:
        f.append(f"ROAS de {pt(r.roas, 2)}x, abaixo do percentil 40 da conta ({pt(t['roas_p40'], 2)}x)")
    if r.ctr <= t["ctr_p25"]:
        f.append(f"CTR de {pt(r.ctr, 2)}%, entre os 25% menores: anúncio atrai poucos cliques")
    if f:
        return "Otimizar", f
    return "Manter", [f"ROAS de {pt(r.roas, 2)}x e CPA de {cur}{pt(r.cpa, 2)} dentro da faixa normal da conta"]


def _labels(roas, cpa, ctr, conversions) -> np.ndarray:
    """As mesmas regras de rule_label, vetorizadas: uma simulação por linha, uma campanha por coluna."""
    valid = np.isfinite(roas) & np.isfinite(cpa) & np.isfinite(ctr)
    roas, cpa, ctr, conversions = (np.where(valid, a, np.nan) for a in (roas, cpa, ctr, conversions))
    q = lambda a, p: np.nanquantile(a, p, axis=1, keepdims=True)
    with np.errstate(invalid="ignore"):
        pause = (roas < 1) | ((roas <= q(roas, .20)) & (cpa >= q(cpa, .80)))
        scale = (roas >= q(roas, .75)) & (cpa <= q(cpa, .50)) & (conversions >= q(conversions, .25))
        improve = (roas <= q(roas, .40)) | (ctr <= q(ctr, .25))
    return np.select([~valid, pause, scale, improve], ["", "Pausar", "Escalar", "Otimizar"], "Manter")


def _class_confidence(df: pd.DataFrame, key: str, labels: pd.Series) -> pd.Series | None:
    """Fração das simulações (semanas sorteadas com reposição) em que a campanha mantém a classe."""
    part = df[df[key].isin(labels.index)]
    week = part["date"].dt.to_period("W").astype(str)
    if week.nunique() < MIN_WEEKS:
        return None
    cols = ["ad_spend", "revenue", "impressions", "clicks", "conversions"]
    sums = part.groupby([week.rename("_week"), key])[cols].sum()
    weeks = sums.index.levels[0]
    weights = np.random.default_rng(SEED).multinomial(len(weeks), np.full(len(weeks), 1 / len(weeks)), DRAWS)
    tot = {c: weights @ sums[c].unstack(key).reindex(columns=labels.index).fillna(0).to_numpy(float) for c in cols}
    with np.errstate(divide="ignore", invalid="ignore"):
        drawn = _labels(tot["revenue"] / tot["ad_spend"], tot["ad_spend"] / tot["conversions"],
                        tot["clicks"] / tot["impressions"] * 100, tot["conversions"])
    return pd.Series((drawn == labels.to_numpy()).mean(axis=0), index=labels.index)


def _ml(feats: pd.DataFrame, labels: pd.Series) -> dict:

    counts = labels.value_counts()
    if len(labels) < MIN_FOR_ML or counts.min() < MIN_PER_CLASS or len(counts) < 2:
        return {"status": "insufficient",
                "message": (f"O modelo supervisionado precisa de pelo menos {MIN_FOR_ML} campanhas classificáveis "
                            f"e {MIN_PER_CLASS} em cada classe; há {plural(len(labels), 'campanha', 'campanhas')} e "
                            + ", ".join(f"{k}: {v}" for k, v in counts.items()) + ".")}
    X = pd.DataFrame({
        "log_spend": np.log1p(feats["ad_spend"]), "roas": feats["roas"], "log_cpa": np.log1p(feats["cpa"]),
        "ctr": feats["ctr"], "conv_rate": feats["conv_rate"].fillna(feats["conv_rate"].median()),
        "log_conversions": np.log1p(feats["conversions"]),
    })
    y = labels.values
    model = RandomForestClassifier(n_estimators=150, min_samples_leaf=2, random_state=SEED, class_weight="balanced")
    cv = StratifiedKFold(n_splits=min(5, int(counts.min())), shuffle=True, random_state=SEED)
    oof = cross_val_predict(model, X, y, cv=cv)                     # previsão fora da amostra
    proba = cross_val_predict(model, X, y, cv=cv, method="predict_proba")
    model.fit(X, y)
    imp = permutation_importance(model, X, y, n_repeats=5, random_state=SEED, scoring="f1_macro")
    importance = sorted(({"feature": ML_FEATURES[c], "importance": clean(m)}
                         for c, m in zip(X.columns, imp.importances_mean)), key=lambda d: -d["importance"])
    classes = list(model.classes_)
    confidence = proba.max(axis=1)
    return {
        "status": "ok",
        "algorithm": "Random Forest (150 árvores)",
        "trained_on": "rótulos gerados pelas regras",
        "cv_folds": cv.n_splits,
        "accuracy": clean(accuracy_score(y, oof)),
        "f1_macro": clean(f1_score(y, oof, average="macro")),
        "importance": importance,
        "predictions": pd.Series(oof, index=feats.index),
        "confidence": pd.Series(confidence, index=feats.index),
        "classes": classes,
    }


def _why_not(r: pd.Series, min_spend: float, cur: str = "") -> str:
    """Motivo, com os números, de uma campanha ter ficado sem classe."""
    missing = [label for col, label in (("roas", "receita"), ("cpa", "conversões"), ("ctr", "cliques ou impressões")) if pd.isna(r[col])]
    if missing:
        return f"sem {' e sem '.join(missing)}"
    reasons = []
    if r["ad_spend"] < min_spend:
        reasons.append(f"investiu {cur}{pt(r['ad_spend'], 0)}, abaixo do mínimo para classificar ({cur}{pt(min_spend, 0)}, percentil 10 da conta)")
    if r["conversions"] < MIN_CONVERSIONS:
        reasons.append(f"teve {pt(r['conversions'], 0)} conversões (mínimo {MIN_CONVERSIONS})")
    return " e ".join(reasons)


def classify(df: pd.DataFrame, key: str = "campaign", days: int | None = None) -> dict:
    """days: tamanho do período pedido no filtro. Não é contado pelas datas porque um arquivo mensal tem um só dia."""
    feats = entity_features(df, key)
    feats = feats[feats["ad_spend"] > 0]
    if days is not None and days < MIN_DAYS:
        return {"status": "insufficient", "total": int(len(feats)),
                "message": f"O período escolhido tem {days} dia{'s' if days > 1 else ''}, e classificar campanhas exige pelo menos "
                           f"{MIN_DAYS}. Amplie o período."}
    complete = feats.dropna(subset=["roas", "cpa", "ctr"])
    spend_p10 = float(feats["ad_spend"].quantile(.10)) if len(feats) else 0.0
    enough = complete[(complete["ad_spend"] >= spend_p10) & (complete["conversions"] >= MIN_CONVERSIONS)]
    insufficient = feats.index.difference(enough.index)
    if len(enough) < 8:
        return {"status": "insufficient", "total": int(len(feats)),
                "message": "Há poucas campanhas com investimento, receita, conversões e cliques suficientes "
                           "para classificar (mínimo 8)."}

    t = thresholds(enough)
    cur = f"{symbol(df['currency'].iloc[0])} " if "currency" in df else ""
    decided = enough.apply(lambda r: rule_label(r, t, cur), axis=1)
    labels = decided.map(lambda x: x[0])
    factors = decided.map(lambda x: x[1])
    ml = _ml(enough, labels)
    confidence = _class_confidence(df, key, labels)

    rows = []
    for name, r in enough.iterrows():
        row = {"campaign": str(name), "class": labels[name], "factors": factors[name],
               "ad_spend": clean(r.ad_spend), "revenue": clean(r.revenue), "roas": clean(r.roas),
               "cpa": clean(r.cpa), "ctr": clean(r.ctr), "conversions": clean(r.conversions)}
        if confidence is not None:
            row["class_confidence"] = clean(confidence[name])
            row["borderline"] = bool(confidence[name] < CONFIDENT)
        if ml["status"] == "ok":
            row["ml_class"] = ml["predictions"][name]
            row["ml_confidence"] = clean(ml["confidence"][name])
            row["agrees"] = row["ml_class"] == row["class"]
        rows.append(row)
    rows.sort(key=lambda r: (CLASSES.index(r["class"]), -(r["ad_spend"] or 0)))

    summary = []
    for c in CLASSES:
        part = enough[labels == c]
        summary.append({"class": c, "count": int(len(part)), "ad_spend": clean(part["ad_spend"].sum()),
                        "revenue": clean(part["revenue"].sum()),
                        "roas": clean(part["revenue"].sum() / part["ad_spend"].sum()) if len(part) else None})

    ml_public = {k: v for k, v in ml.items() if k not in ("predictions", "confidence")}
    if ml["status"] == "ok":
        disagree = [r for r in rows if not r["agrees"]]
        ml_public["disagreements"] = len(disagree)
        ml_public["note"] = ("O modelo foi treinado para reproduzir as regras, então a concordância alta mede "
                             "a consistência delas, não uma validação independente. As divergências são casos de "
                             "borda que merecem revisão manual.")
    return {
        "status": "ok",
        "method": "Regras com limites relativos à sua conta",
        "thresholds": {k: clean(v) for k, v in t.items()},
        "rules": [
            "Pausar: ROAS abaixo de 1x, ou ROAS entre os 20% menores com CPA entre os 20% maiores.",
            "Escalar: ROAS entre os 25% maiores, CPA abaixo da mediana e conversões acima do percentil 25.",
            "Otimizar: ROAS abaixo do percentil 40 ou CTR entre os 25% menores.",
            "Manter: demais campanhas.",
        ],
        "confidence_method": (f"Confiança: em {DRAWS} simulações com semanas sorteadas, quantas vezes a campanha fica na mesma classe. "
                              f"Abaixo de {CONFIDENT:.0%} é caso de borda." if confidence is not None else None),
        "summary": summary,
        "rows": rows,
        "classified": int(len(enough)),
        "not_classified": int(len(insufficient)),
        "not_classified_rows": [{"campaign": str(name), "reason": _why_not(feats.loc[name], spend_p10, cur)}
                                for name in feats.loc[insufficient].sort_values("ad_spend", ascending=False).index],
        "not_classified_reason": (f"Investimento abaixo de {cur}{pt(spend_p10, 2)} (percentil 10) ou menos de "
                                  f"{MIN_CONVERSIONS} conversões, ou sem receita, cliques ou impressões."),
        "ml": ml_public,
    }
