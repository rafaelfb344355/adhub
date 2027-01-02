"""Mede os modelos do AdHub em lojas simuladas, onde a resposta certa é conhecida.

Em dados reais não se sabe qual campanha "de fato" estava em desgaste nem quanto cada real a mais
traria. Por isso cada modelo é testado em lojas simuladas com o mesmo calendário de varejo da base de
demonstração, sempre contra alternativas simples.

  1. Desgaste:       recall, atraso até o aviso e alarmes falsos, contra a regra "caiu 30% em 4 semanas", com e
                     sem os filtros de volume e de sazonalidade do modelo.
  2. Verba:          ganho real da recomendação contra a regra antiga, ROAS médio e o ótimo teórico.
  3. Classificação:  a confiança informada corresponde à estabilidade da classe?
  4. Risco futuro:   um classificador supervisionado bate as referências simples? (experimento)

Uso: python scripts/avaliar_modelos.py [--lojas 100]
Saída: tabelas no terminal e docs/resultados_modelos.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from machine_learning import budget_optimizer as bo  # noqa: E402
from machine_learning import classification, trend_detection as td  # noqa: E402
from scripts.gerar_dados_demo import CAMPAIGNS, CMV_SHARE, MARKETPLACES, season  # noqa: E402

DAYS = pd.date_range("2025-01-01", "2025-12-31", freq="D")
SEASON = np.array([season(d) for d in DAYS])
WEEKEND = np.array([d.day_of_week >= 5 for d in DAYS])
NAMES = [c[1] for c in CAMPAIGNS]
K = len(CAMPAIGNS)
SPEND0, CPC0, CR0, TICKET0, CTR0 = (np.array([c[j] for c in CAMPAIGNS], float) for j in (4, 5, 6, 7, 8))
CMV = np.array([CMV_SHARE[c[3]] for c in CAMPAIGNS])
WEEKLY = np.array([[1.25 if c[0] in MARKETPLACES else .9] for c in CAMPAIGNS])


def _ar(rng, shape, sd, phi):
    """Ruído diário com um componente que persiste entre semanas (phi=0: independente)."""
    weeks = shape[1] // 7 + 1
    e = rng.normal(0, 1, (shape[0], weeks))
    for w in range(1, weeks):
        e[:, w] = phi * e[:, w - 1] + np.sqrt(1 - phi ** 2) * e[:, w]
    return np.repeat(e, 7, axis=1)[:, :shape[1]] * sd


def shop(rng, *, fade=None, beta=None, budget_sd=0.0, drift_sd=0.0, phi=0.0):
    """Uma loja de um ano. Devolve (dados, conversões esperadas por dia).

    fade: (campanha, dia inicial, dias até o fundo, fundo) multiplica CTR e conversão.
    beta: elasticidade verdadeira do gasto por campanha (None = 1, retorno constante).
    budget_sd: o gestor muda o orçamento a cada duas semanas com esse desvio (log).
    drift_sd/phi: oscilação semanal persistente de CTR e conversão (teste de estresse).
    """
    T = len(DAYS)
    noise = lambda sd: rng.normal(0, sd, (K, T))
    budget = np.repeat(rng.normal(0, 1, (K, T // 14 + 1)), 14, axis=1)[:, :T] * budget_sd
    spend = SPEND0[:, None] * SEASON[:, 0] * np.linspace(.9, 1.15, T) * np.exp(noise(.12) + budget)
    cpc = CPC0[:, None] * np.where(np.isin(DAYS.month, (11, 12)), 1.25, 1.0) * np.exp(noise(.08))
    decay = np.ones((K, T))
    if fade:
        c, start, length, floor = fade
        decay[c] = np.clip(1 - (np.arange(T) - start) / length * (1 - floor), floor, 1)
    drift = np.exp(_ar(rng, (K, T), drift_sd, phi)) if drift_sd else 1.0
    clicks = np.maximum(1, spend / cpc)
    if beta is not None:                     # retorno decrescente em torno do gasto típico da campanha
        typical = SPEND0[:, None] * 1.02
        clicks = np.maximum(1, clicks * (spend / typical) ** (beta[:, None] - 1))
    ctr = CTR0[:, None] * np.exp(noise(.10)) * decay * drift
    cr = CR0[:, None] * SEASON[:, 1] * np.where(WEEKEND, WEEKLY, 1.0) * np.exp(noise(.15)) * decay * drift
    expected = clicks * np.minimum(cr, .5)
    conv = rng.poisson(expected)
    revenue = conv * TICKET0[:, None] * np.exp(noise(.10))
    c, t = np.meshgrid(np.arange(K), np.arange(T), indexing="ij")
    df = pd.DataFrame({"date": DAYS[t.ravel()], "campaign": np.array(NAMES)[c.ravel()], "ad_spend": spend.ravel(),
                       "clicks": np.round(clicks).ravel(), "impressions": np.round(clicks / ctr).ravel(), "conversions": conv.ravel().astype(float),
                       "revenue": revenue.ravel(), "cogs": (revenue * CMV[:, None]).ravel()})
    return df, expected


def simple_rule(df: pd.DataFrame, filters: bool = False) -> set[tuple]:
    """Alternativa simples ao modelo de desgaste: CTR ou conversão das últimas 4 semanas 30% abaixo das 4 anteriores.

    filters=True dá à regra as duas proteções que o modelo tem: ignora campanhas com pouco volume e desconta a
    mudança mediana das outras campanhas. Sem isso, parte da vantagem do modelo viria só dos filtros."""
    end = df["date"].max()
    ago = (end - df["date"]).dt.days
    four = lambda lo: df[(ago >= lo) & (ago < lo + 28)].groupby("campaign")[["clicks", "impressions", "conversions"]].sum()
    now, before = four(0), four(28)
    ratio = lambda a, b: (now[a] / now[b]) / (before[a] / before[b])
    found = set()
    for metric, r in (("ctr", ratio("clicks", "impressions")), ("conv_rate", ratio("conversions", "clicks"))):
        if filters:
            r = r / pd.Series({c: r.drop(c).median() for c in r.index})
            enough = before["clicks"] / 4 >= td.MIN_CLICKS
            if metric == "conv_rate":
                enough &= before["conversions"] / 4 >= td.MIN_CONVERSIONS
            r = r[enough]
        found |= {(c, metric) for c in r.index[r - 1 <= -td.MIN_CHANGE]}
    return found


def eval_trend(n: int) -> dict:
    """Recall e atraso com um desgaste plantado; alarmes falsos em lojas sem problema, verificadas a cada 4 semanas."""
    model = lambda df: {(i["scope"], i["metric"]) for i in td.detect(df)["items"]}
    out = {}
    for label, kw in (("ruído independente", {}), ("oscilação persistente (estresse)", {"drift_sd": .12, "phi": .6})):
        rng = np.random.default_rng(101)
        res = {k: {"fim": 0, "ano": 0, "atrasos": []} for k in ("modelo", "regra_simples", "regra_com_filtros")}
        for _ in range(n):
            clean, _ = shop(rng, **kw)
            # desgaste plantado: só em campanhas com volume, início entre abril e agosto, 30 a 90 dias até cair 35 a 65%
            c, start = int(rng.choice([1, 2, 4, 5, 6, 7, 8])), int(rng.integers(100, 240))
            bad, _ = shop(rng, fade=(c, start, int(rng.integers(30, 90)), float(rng.uniform(.35, .65))), **kw)
            for name, detect in (("modelo", model), ("regra_simples", simple_rule),
                                 ("regra_com_filtros", lambda d: simple_rule(d, filters=True))):
                checks = [bool(detect(clean[clean["date"] <= DAYS[d]])) for d in range(len(DAYS) - 1, 83, -28)]
                res[name]["fim"] += checks[0]
                res[name]["ano"] += any(checks)
                for week in range(2, 17):
                    got = detect(bad[bad["date"] <= DAYS[start + 7 * week]])
                    if got & {(NAMES[c], "ctr"), (NAMES[c], "conv_rate")}:
                        res[name]["atrasos"].append(week)
                        break
        out[label] = {"lojas": n} | {name: {
            "recall_16_semanas": len(v["atrasos"]) / n, "atraso_mediano_semanas": float(np.median(v["atrasos"])) if v["atrasos"] else None,
            "lojas_com_alarme_falso_no_fim_do_ano": v["fim"] / n, "lojas_com_alarme_falso_em_algum_mes": v["ano"] / n} for name, v in res.items()}
    return out


def eval_budget(n: int) -> dict:
    """Ganho verdadeiro (margem esperada em 28 dias) de cada política, com a mesma verba total e limite de ±20%."""
    out = {}
    for label, sd in (("orçamento quase fixo", 0.0), ("orçamento varia 25%", 0.25)):
        rng = np.random.default_rng(102)
        gains = {k: [] for k in ("recomendador", "roas_medio", "regra_antiga", "otimo_teorico")}
        errors, cover, recommended = [], [], 0
        for _ in range(n):
            beta = rng.uniform(.4, .95, K)
            df, expected = shop(rng, beta=beta, budget_sd=sd)
            spend = df["ad_spend"].to_numpy().reshape(K, -1)[:, -28:].sum(axis=1)
            value = (expected[:, -28:].sum(axis=1)) * TICKET0 * (1 - CMV)
            true_gain = lambda new: float((value * ((new / spend) ** beta - 1)).sum() / value.sum() * 100)
            r = bo.recommend(df)
            new = spend.copy()
            for row in r.get("rows", []):
                j = NAMES.index(row["campaign"])
                errors.append(row["elasticity"] - beta[j])
                new[j] = row["suggested"]
            if r["status"] == "ok":
                recommended += 1
                gains["recomendador"].append(true_gain(new))
                g = true_gain(new) / 100 * value.sum()
                cover.append(r["gain_low"] <= g <= r["gain_high"])
            else:
                gains["recomendador"].append(0.0)
            obs = df.assign(m=df["revenue"] - df["cogs"])
            last = obs[obs["date"] > DAYS[-1] - pd.Timedelta(days=28)].groupby("campaign")[["m", "revenue"]].sum().reindex(NAMES)
            gains["roas_medio"].append(true_gain(bo.allocate(spend, np.maximum(last["m"].to_numpy(), 1.0), np.full(K, .95))))
            # regra antiga: 10% da verba da plataforma de pior ROAS do ano vai para a de melhor
            plat = np.array([c[0] for c in CAMPAIGNS])
            year = df.groupby("campaign")[["ad_spend", "revenue"]].sum().reindex(NAMES).groupby(plat).sum()
            ratio = year["revenue"] / year["ad_spend"]
            best, worst = plat == ratio.idxmax(), plat == ratio.idxmin()
            old = spend.copy()
            moved = .10 * spend[worst].sum()
            old[worst] *= .9
            old[best] += moved * spend[best] / spend[best].sum()
            gains["regra_antiga"].append(true_gain(old))
            gains["otimo_teorico"].append(true_gain(bo.allocate(spend, value, beta)))
        # diferença loja a loja contra o ROAS médio, com intervalo de 95% por bootstrap
        diff = np.array(gains["recomendador"]) - np.array(gains["roas_medio"])
        boot = np.random.default_rng(0).choice(diff, (5000, n)).mean(axis=1)
        out[label] = {"lojas": n, "recomendou_em": recommended / n,
                      "ganho_margem_pct": {k: {"media": float(np.mean(v)), "pior_10pct": float(np.percentile(v, 10))} for k, v in gains.items()},
                      "erro_medio_elasticidade": float(np.mean(errors)), "erro_absoluto_elasticidade": float(np.mean(np.abs(errors))),
                      "vantagem_sobre_roas_medio_pp": {"media": float(diff.mean()), "ic95": [float(x) for x in np.percentile(boot, [2.5, 97.5])],
                                                       "melhor_em": float((diff > 0).mean())},
                      "cobertura_faixa_80": float(np.mean(cover)) if cover else None}
    return out


def eval_confidence(n: int) -> dict:
    """Classifica a loja com 90 dias e confere com a classe obtida em outros 90 dias sorteados do mesmo processo."""
    rng = np.random.default_rng(103)
    conf, same = [], []
    for _ in range(n):
        level = np.exp(rng.normal(0, .35, K))                     # lojas com campanhas de qualidades diferentes
        pair = []
        for _ in range(2):
            df, _ = shop(rng)
            df = df[(df["date"] >= "2025-06-16") & (df["date"] <= "2025-09-14")].copy()
            mult = df["campaign"].map(dict(zip(NAMES, level)))
            keep = rng.binomial(df["conversions"].astype(int), np.clip(mult / 3, 0, 1))
            df["revenue"] = df["revenue"] * np.where(df["conversions"] > 0, keep / df["conversions"].where(df["conversions"] > 0, 1), 0)
            df["conversions"] = keep.astype(float)
            pair.append(classification.classify(df))
        if any(p["status"] != "ok" for p in pair):
            continue
        other = {r["campaign"]: r["class"] for r in pair[1]["rows"]}
        for r in pair[0]["rows"]:
            if r["campaign"] in other:
                conf.append(r["class_confidence"])
                same.append(other[r["campaign"]] == r["class"])
    conf, same = np.array(conf), np.array(same)
    bins = [(0, .5), (.5, .7), (.7, .9), (.9, 1.01)]
    return {"campanhas": len(conf), "estabilidade_geral": float(same.mean()),
            "faixas": [{"confianca": f"{int(a * 100)}–{min(int(b * 100), 100)}%", "campanhas": int(((conf >= a) & (conf < b)).sum()),
                        "mantiveram_a_classe": float(same[(conf >= a) & (conf < b)].mean()) if ((conf >= a) & (conf < b)).any() else None}
                       for a, b in bins]}


def eval_future_risk() -> dict:
    """Experimento: prever, na base de demonstração, se o ROAS da campanha cai 20%+ nas 4 semanas seguintes.

    Validação temporal: treina só com semanas cujo desfecho já era conhecido e testa no trimestre seguinte."""
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import average_precision_score, roc_auc_score
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    raw = pd.read_csv(ROOT / "sample_data" / "demo_loja_brasil_2025.csv", sep=";", decimal=",")
    raw["week"] = pd.to_datetime(raw["data"], format="%d/%m/%Y").dt.to_period("W")
    g = raw.groupby(["campanha", "week"])[["investimento", "receita", "cliques", "impressoes", "conversoes"]].sum()
    rows = []
    for name, part in g.groupby(level=0):
        p = part.droplevel(0)
        roll = lambda n: p.rolling(n).sum()
        four, prev = roll(4), roll(4).shift(4)
        nxt = four.shift(-4)
        roas = lambda f: f["receita"] / f["investimento"]
        ratio = lambda col, by: np.log((four[col] / four[by]) / (prev[col] / prev[by]))
        rows.append(pd.DataFrame({"t": np.arange(len(p)), "roas": np.log(roas(four)), "d_roas": np.log(roas(four) / roas(prev)),
                                  "d_ctr": ratio("cliques", "impressoes"), "d_cr": ratio("conversoes", "cliques"),
                                  "d_cpc": ratio("investimento", "cliques"), "d_spend": np.log(four["investimento"] / prev["investimento"]),
                                  "y": (roas(nxt) < .8 * roas(four)).where(nxt["receita"].notna())}).replace([np.inf, -np.inf], np.nan).dropna())
    d = pd.concat(rows)
    d["y"] = d["y"].astype(int)
    X = ["roas", "d_roas", "d_ctr", "d_cr", "d_cpc", "d_spend"]
    pred = {"logistica": [], "gradient_boosting": [], "queda_recente": []}
    truth = []
    for start in range(24, int(d["t"].max()) + 1, 4):
        train, test = d[d["t"] + 4 < start], d[(d["t"] >= start) & (d["t"] < start + 4)]
        if train["y"].nunique() < 2 or test.empty:
            continue
        pred["logistica"] += list(make_pipeline(StandardScaler(), LogisticRegression()).fit(train[X], train["y"]).predict_proba(test[X])[:, 1])
        pred["gradient_boosting"] += list(HistGradientBoostingClassifier(max_depth=3, max_iter=80, random_state=0).fit(train[X], train["y"]).predict_proba(test[X])[:, 1])
        pred["queda_recente"] += list(-test["d_roas"])
        truth += list(test["y"])
    return {"exemplos_teste": len(truth), "taxa_de_queda": float(np.mean(truth)),
            "modelos": {k: {"auc": float(roc_auc_score(truth, v)), "precisao_media": float(average_precision_score(truth, v))} for k, v in pred.items()}}


PARTS = {"desgaste": eval_trend, "verba": eval_budget, "confianca": eval_confidence}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lojas", type=int, default=100)
    ap.add_argument("--parte", choices=[*PARTS, "risco"], action="append", help="mede só esta parte (pode repetir)")
    args = ap.parse_args()
    target = ROOT / "docs" / "resultados_modelos.json"
    out = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
    for name in args.parte or [*PARTS, "risco"]:
        out[name] = eval_future_risk() if name == "risco" else PARTS[name](args.lojas)
        print(f"\n== {name} ==\n" + json.dumps(out[name], ensure_ascii=False, indent=2))
    target.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
