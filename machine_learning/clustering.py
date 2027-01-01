"""Agrupamento (K-Means) de campanhas ou segmentos com comportamento parecido.

Features: investimento (log), ROAS, CPA (log), CTR e taxa de conversão,
padronizadas (média 0, desvio 1). O número de grupos k vai de 2 a 5 e é
escolhido pelo maior silhouette score. Cada grupo recebe um nome derivado do
seu centróide em relação à mediana geral, para ser lido sem estatística.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
# Importadas no carregamento do módulo (não dentro das funções): importar a mesma biblioteca
# em duas requisições simultâneas causa deadlock de importação no Python.
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler

from machine_learning.common import clean, entity_features, pt

FEATURES = ["log_spend", "roas", "log_cpa", "ctr", "conv_rate"]
MIN_ENTITIES = 10
K_RANGE = range(2, 6)  # até 5 grupos: legível e cabe na escala de cores validada
SEED = 42
MAX_POINTS = 1500


def _describe(agg_roas: float, overall_roas: float, center: pd.Series, overall: pd.Series,
              spread: pd.Series) -> tuple[str, list[str]]:
    """Nome curto a partir do ROAS agregado do grupo (o número que o usuário vê) e do
    investimento típico; traços secundários pelos desvios do centróide."""
    ratio = agg_roas / overall_roas if overall_roas else 1
    ret = "Alto retorno" if ratio >= 1.25 else "Baixo retorno" if ratio <= 0.8 else "Retorno médio"
    spend_ratio = center["ad_spend"] / overall["ad_spend"] if overall["ad_spend"] else 1
    vol = "alto investimento" if spend_ratio >= 1.5 else "baixo investimento" if spend_ratio <= 0.67 else "investimento médio"
    z = (center - overall) / spread.replace(0, np.nan)
    traits = []
    for col, label, hi, lo in (("cpa", "CPA", "alto", "baixo"), ("ctr", "CTR", "alto", "baixo"),
                               ("conv_rate", "conversão", "alta", "baixa")):
        if abs(z[col]) > 0.5:
            traits.append((abs(z[col]), f"{label} {hi if z[col] > 0 else lo}"))
    traits.sort(reverse=True)
    return f"{ret}, {vol}", [t for _, t in traits]


def cluster(df: pd.DataFrame, key: str) -> dict:

    feats = entity_features(df, key)
    usable = feats.dropna(subset=["ad_spend", "roas", "cpa", "ctr", "conv_rate"])
    usable = usable[usable["ad_spend"] > 0]
    dropped = int(len(feats) - len(usable))
    base = {"entity_count": int(len(feats)), "used": int(len(usable)), "dropped": dropped}
    if len(usable) < MIN_ENTITIES:
        return {**base, "status": "insufficient",
                "message": f"O agrupamento precisa de pelo menos {MIN_ENTITIES} itens com investimento, receita, "
                           f"conversões, cliques e impressões; há {len(usable)}."}

    X = pd.DataFrame({
        "log_spend": np.log1p(usable["ad_spend"]), "roas": usable["roas"],
        "log_cpa": np.log1p(usable["cpa"]), "ctr": usable["ctr"], "conv_rate": usable["conv_rate"],
    })
    Xs = StandardScaler().fit_transform(X)

    scores = {}
    models = {}
    for k in K_RANGE:
        if k >= len(usable):
            break
        km = KMeans(n_clusters=k, n_init=10, random_state=SEED).fit(Xs)
        if len(set(km.labels_)) < 2:
            continue
        scores[k] = float(silhouette_score(Xs, km.labels_))
        models[k] = km
    best_k = max(scores, key=scores.get)
    labels = models[best_k].labels_

    usable = usable.assign(cluster=labels)
    overall = usable[["ad_spend", "roas", "cpa", "ctr", "conv_rate"]].median()
    overall_roas = usable["revenue"].sum() / usable["ad_spend"].sum()
    spread = usable[["ad_spend", "roas", "cpa", "ctr", "conv_rate"]].std()
    total_spend = usable["ad_spend"].sum()

    groups = []
    for c, part in usable.groupby("cluster"):
        agg_roas = part["revenue"].sum() / part["ad_spend"].sum()
        agg_cpa = part["ad_spend"].sum() / part["conversions"].sum() if part["conversions"].sum() else np.nan
        agg_ctr = part["clicks"].sum() / part["impressions"].sum() * 100 if part["impressions"].sum() else np.nan
        center = part[["ad_spend", "roas", "cpa", "ctr", "conv_rate"]].median()
        name, traits = _describe(agg_roas, overall_roas, center, overall, spread)
        top = part.sort_values("ad_spend", ascending=False).head(3).index.tolist()
        groups.append({"id": int(c), "name": name, "traits": traits, "size": int(len(part)),
                       "ad_spend": clean(part["ad_spend"].sum()), "revenue": clean(part["revenue"].sum()),
                       "spend_share": clean(part["ad_spend"].sum() / total_spend * 100),
                       "roas": clean(agg_roas), "cpa": clean(agg_cpa), "ctr": clean(agg_ctr),
                       "median_spend": clean(center["ad_spend"]), "examples": [str(t) for t in top]})

    # Ordena por ROAS (grupo 1 = maior retorno) e renumera; nomes repetidos ganham sufixo.
    groups.sort(key=lambda g: -(g["roas"] or 0))
    remap = {g["id"]: i + 1 for i, g in enumerate(groups)}
    counts: dict[str, int] = {}
    for g in groups:
        counts[g["name"]] = counts.get(g["name"], 0) + 1
    seen: dict[str, int] = {}
    for i, g in enumerate(groups):
        g["id"] = i + 1
        if counts[g["name"]] > 1:  # nomes repetidos: diferencia pelo traço mais marcante
            base_name = g["name"]
            g["name"] = f"{base_name} · {g['traits'][0]}" if g["traits"] else base_name
            seen[g["name"]] = seen.get(g["name"], 0) + 1
            if seen[g["name"]] > 1:
                g["name"] += f" ({seen[g['name']]})"
        g["summary"] = (f"{g['size']} {'item' if g['size'] == 1 else 'itens'}, {pt(g['spend_share'], 0)}% do investimento, "
                        f"ROAS {pt(g['roas'], 2)}x" + (f"; {', '.join(g['traits'])}" if g["traits"] else ""))

    points = usable.assign(cluster=usable["cluster"].map(remap)).sort_values("ad_spend", ascending=False)
    points = points.head(MAX_POINTS)
    return {
        **base, "status": "ok", "k": int(best_k),
        "silhouette": {str(k): round(v, 4) for k, v in scores.items()},
        "silhouette_best": round(scores[best_k], 4),
        "features": ["investimento (log)", "ROAS", "CPA (log)", "CTR", "taxa de conversão"],
        "groups": groups,
        "points": [{"name": str(i), "cluster": int(r.cluster), "ad_spend": clean(r.ad_spend), "roas": clean(r.roas)}
                   for i, r in points.iterrows()],
        "overall_roas": clean(overall_roas),
        "quality": ("boa" if scores[best_k] >= 0.5 else "moderada" if scores[best_k] >= 0.25 else "fraca"),
    }
