"""Recomendador de verba: como redistribuir o MESMO orçamento entre as campanhas.

Levar verba para quem tem o maior ROAS supõe que o ROAS não muda quando o gasto sobe. Em geral ele
cai (retorno decrescente). O que importa é o retorno marginal: quanto volta do próximo real.

1. Curva de resposta: conversões_it = exp(campanha_i + ritmo_i * t + dia_t + b_i * log(gasto_it)),
   regressão de Poisson. O efeito do dia absorve o que é comum a todas as campanhas (sazonalidade, fim de semana),
   para não confundir "gastei mais na Black Friday" com "gastar mais vende mais". O ritmo próprio de
   cada campanha absorve melhora ou desgaste ao longo do tempo.
   b_i é a elasticidade: +10% de verba traz cerca de b_i x 10% a mais de conversões.
2. Encolhimento bayesiano: com poucos dados, b_i fica perto da média da conta, que por sua vez parte
   de 0,7 (a mesma suposição de retorno marginal de 70% que o alerta "Potencial de escala" já usava).
3. Otimização: iguala o retorno marginal entre as campanhas, com mudança de no máximo MAX_CHANGE em
   cada uma e verba total constante. Com custo dos produtos em ao menos MIN_COST_COVERAGE da receita de cada
   campanha, otimiza a margem; senão, a receita.
4. Incerteza: simula elasticidades e volume de conversões; devolve a faixa de 80% do ganho e a chance de
   ganho positivo. Abaixo de MIN_PROB não recomenda nada.

Limite: são dados observacionais. Se alguém aumenta a verba justamente quando a campanha vai bem, a
elasticidade sai superestimada. A recomendação é um teste gradual, não uma certeza.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from machine_learning.common import clean, plural, pt
from services.metrics import MIN_COST_COVERAGE

# Medido em docs/MODELOS.md: o que o plano rendeu quando a resposta certa era conhecida. Aparece junto de toda estimativa.
VALIDATION = "Em 100 lojas simuladas, o ganho médio de margem foi de 6,6%; em conta real ainda não foi testado."
PRIOR_MEAN, PRIOR_SD = 0.70, 0.20     # elasticidade média antes de ver os dados
BETWEEN_SD = 0.15                     # quanto as campanhas podem diferir entre si
BETA_MIN, BETA_MAX = 0.05, 0.95
FIT_DAYS = 180
RECENT_DAYS = 28
MIN_FIT_DAYS = 56
MIN_CAMPAIGN_DAYS = 28                # dias com gasto por campanha: com meia dúzia de registros não há curva a estimar
MIN_NEW_CUSTOMERS_PCT = 30            # abaixo disso o aumento leva ressalva (corte escolhido pela equipe, não medido)
MAX_CAMPAIGNS = 30
MIN_CONVERSIONS = 20                  # no período recente, para a campanha entrar na redistribuição
MAX_CHANGE = 0.20
MIN_MOVE = 0.02                       # mudanças menores que 2% não valem o trabalho
MIN_PROB = 0.80
DRAWS = 2000
SEED = 42


def _solve(H: np.ndarray, b: np.ndarray) -> np.ndarray:
    return np.linalg.solve(H + np.eye(len(H)) * 1e-6 * max(1.0, np.trace(H) / len(H)), b)


def fit_elasticities(df: pd.DataFrame, key: str) -> pd.DataFrame:
    """Elasticidade por campanha (beta, sd) já encolhida. Índice = campanha."""
    d = df[(df["ad_spend"] > 0) & df["conversions"].notna()].groupby([key, "date"], as_index=False)[["ad_spend", "conversions"]].sum()
    names = list(d[key].unique())
    i = pd.Categorical(d[key], categories=names).codes
    t, _ = pd.factorize(d["date"])
    n, T, k = len(d), int(t.max()) + 1, len(names)
    x = np.log(d["ad_spend"].to_numpy())
    x = x - (np.bincount(i, x) / np.bincount(i))[i]
    y = d["conversions"].to_numpy(dtype=float)
    day = (d["date"] - d["date"].min()).dt.days.to_numpy(float)
    pace = np.zeros((n, k))
    pace[np.arange(n), i] = (day - day.mean()) / max(day.std(), 1)

    def regress(slopes: np.ndarray, prior_mean: np.ndarray, prior_prec: np.ndarray):
        """Poisson com efeitos de campanha e dia e inclinações `slopes` com prior normal."""
        m = slopes.shape[1]
        f = 2 * k + T
        X = np.zeros((n, f + m))
        X[np.arange(n), i] = 1
        X[np.arange(n), k + t] = 1
        X[:, k + T:f] = pace
        X[:, f:] = slopes
        prec = np.r_[np.full(k, 1e-4), np.full(T, 1e-1), np.full(k, 1e-1), prior_prec]
        mean = np.r_[np.zeros(f), prior_mean]
        coef = mean.copy()
        coef[:k] = np.log(np.maximum(np.bincount(i, y, k), .5) / np.bincount(i, minlength=k))
        phi = 1.0
        for _ in range(15):                                   # Newton (IRLS)
            mu = np.exp(np.clip(X @ coef, -20, 20))
            phi = max(1.0, float(((y - mu) ** 2 / np.maximum(mu, 1e-6)).sum() / max(n - f - m, 1)))
            H = (X * (mu / phi)[:, None]).T @ X + np.diag(prec)
            step = _solve(H, X.T @ ((y - mu) / phi) - prec * (coef - mean))
            coef = coef + np.clip(step, -2, 2)
            if np.abs(step).max() < 1e-5:
                break
        cov = np.linalg.inv(H)
        return coef[f:], np.sqrt(np.diag(cov)[f:])

    pooled, pooled_sd = regress(x[:, None], np.array([PRIOR_MEAN]), np.array([PRIOR_SD ** -2]))
    S = np.zeros((n, k))
    S[np.arange(n), i] = x
    spread = np.sqrt(BETWEEN_SD ** 2 + pooled_sd[0] ** 2)
    beta, sd = regress(S, np.full(k, pooled[0]), np.full(k, spread ** -2))
    return pd.DataFrame({"beta": np.clip(beta, BETA_MIN, BETA_MAX), "sd": sd}, index=names).assign(
        pooled=float(pooled[0]), pooled_sd=float(pooled_sd[0]))


def allocate(spend: np.ndarray, value: np.ndarray, beta: np.ndarray, max_change: float = MAX_CHANGE) -> np.ndarray:
    """Maximiza sum(value * (s/spend)^beta) com soma constante e limites por campanha (bisseção no multiplicador)."""
    lo_s, hi_s, total = spend * (1 - max_change), spend * (1 + max_change), spend.sum()
    marginal = beta * value / spend

    def at(lam):
        return np.clip(spend * (marginal / lam) ** (1 / (1 - beta)), lo_s, hi_s)
    lo, hi = marginal[marginal > 0].min() * 1e-3, marginal.max() * 1e3
    for _ in range(80):
        mid = np.sqrt(lo * hi)
        lo, hi = (mid, hi) if at(mid).sum() > total else (lo, mid)
    return at(np.sqrt(lo * hi))


def _few_new_customers(recent: pd.DataFrame, rows: list[dict], key: str) -> str | None:
    """Ressalva para quem recebe aumento e quase só vende a quem já é cliente (busca da marca, remarketing): a plataforma
    credita a venda, mas parte dela aconteceria sem o anúncio. Não muda a conta do plano."""
    if "new_customers" not in recent:
        return None
    known = recent[recent["new_customers"].notna() & recent["conversions"].notna()].groupby(key)[["new_customers", "conversions"]].sum()
    share = (known["new_customers"] / known["conversions"].where(known["conversions"] > 0) * 100).dropna()
    low = [(r["campaign"], share[r["campaign"]]) for r in rows
           if r["change_pct"] >= MIN_MOVE * 100 and share.get(r["campaign"], 100) < MIN_NEW_CUSTOMERS_PCT]
    if not low:
        return None
    parts = [f"{pt(pct, 0)}% das vendas de {name}" for name, pct in low]
    return (f"Só {' e '.join([', '.join(parts[:-1]), parts[-1]] if len(parts) > 1 else parts)} são de clientes novos. "
            "Parte delas poderia acontecer sem o anúncio. Faça um teste antes de aumentar.")


def recommend(df: pd.DataFrame, key: str = "campaign", max_change: float = MAX_CHANGE) -> dict:
    end = df["date"].max().normalize()
    df = df[df["date"] > end - pd.Timedelta(days=FIT_DAYS)]
    recent = df[df["date"] > end - pd.Timedelta(days=RECENT_DAYS)]
    active = set(df[(df["date"] > end - pd.Timedelta(days=7)) & (df["ad_spend"] > 0)][key])
    days = df[df["ad_spend"] > 0].groupby(key)["date"].nunique()
    g = recent.groupby(key)[["ad_spend", "conversions", "revenue"]].sum(min_count=1)
    g = g[(g["ad_spend"] > 0) & (g["conversions"] >= MIN_CONVERSIONS) & (g["revenue"] > 0) & g.index.isin(active)
          & (days.reindex(g.index) >= MIN_CAMPAIGN_DAYS)]
    g = g.sort_values("ad_spend", ascending=False).head(MAX_CAMPAIGNS)
    history = int(df["date"].nunique())
    if len(g) < 3 or history < MIN_FIT_DAYS:
        return {"status": "insufficient", "message": (f"O recomendador precisa de 3 campanhas ativas com {MIN_CONVERSIONS}+ conversões nos últimos "
                                                      f"{RECENT_DAYS} dias e {MIN_CAMPAIGN_DAYS} dias com gasto, além de {MIN_FIT_DAYS} dias de histórico na conta; há {plural(len(g), 'campanha', 'campanhas')} e {plural(history, 'dia', 'dias')}.")}
    fit = fit_elasticities(df[df[key].isin(g.index)], key).reindex(g.index)

    # Margem antes da mídia: só quando TODAS as campanhas informam o custo de quase toda a receita. Senão compararia receita com
    # margem, ou julgaria a campanha pelos poucos produtos com custo.
    margin = pd.Series(1.0, index=g.index)
    basis = "receita"
    if "cogs" in recent:
        known = recent[recent["cogs"].notna() & recent["revenue"].notna()].groupby(key)[["revenue", "cogs"]].sum()
        share = (1 - known["cogs"] / known["revenue"].where(known["revenue"] > 0)).reindex(g.index)
        covered = (known["revenue"] / g["revenue"] * 100).reindex(g.index)
        if (covered >= MIN_COST_COVERAGE).all() and (share > 0).all():
            margin, basis = share, "margem"
    spend, revenue = g["ad_spend"].to_numpy(float), g["revenue"].to_numpy(float)
    value, beta = revenue * margin.to_numpy(float), fit["beta"].to_numpy(float)
    new = allocate(spend, value, beta, max_change)
    moves = np.abs(new / spend - 1) >= MIN_MOVE

    rng = np.random.default_rng(SEED)
    shared = rng.normal(0, 1, (DRAWS, 1)) * float(fit["pooled_sd"].iloc[0])
    own = np.sqrt(np.maximum(fit["sd"].to_numpy() ** 2 - float(fit["pooled_sd"].iloc[0]) ** 2, 1e-4))
    b = np.clip(beta + shared + rng.normal(0, 1, (DRAWS, len(g))) * own, 0.0, 1.0)
    conv = g["conversions"].to_numpy(float)
    level = rng.gamma(conv, 1 / conv, (DRAWS, len(g)))
    lift = (new / spend) ** b - 1
    gain = (value * level * lift).sum(axis=1)
    gain_rev = (revenue * level * lift).sum(axis=1)
    prob = float((gain > 0).mean())
    lo, hi = np.percentile(gain, [10, 90])
    rows = [{"campaign": str(name), "spend": clean(spend[j]), "suggested": clean(new[j]), "change_pct": clean((new[j] / spend[j] - 1) * 100),
             "roas": clean(revenue[j] / spend[j]), "elasticity": clean(beta[j]), "elasticity_sd": clean(fit["sd"].iloc[j]),
             "marginal_return": clean(beta[j] * value[j] / spend[j])} for j, name in enumerate(g.index)]
    rows.sort(key=lambda r: -r["change_pct"])
    ok = prob >= MIN_PROB and moves.sum() >= 2
    return {
        "status": "ok" if ok else "no_change",
        "message": None if ok else "Nenhuma redistribuição mostrou ganho com segurança suficiente: mantenha a divisão atual da verba.",
        "basis": basis, "days": RECENT_DAYS, "fit_days": history, "max_change_pct": clean(max_change * 100),
        "total_spend": clean(spend.sum()), "moved": clean(np.maximum(new - spend, 0).sum()),
        "gain": clean(gain.mean()), "gain_low": clean(lo), "gain_high": clean(hi), "gain_revenue": clean(gain_rev.mean()),
        "gain_pct": clean(gain.mean() / value.sum() * 100) if value.sum() > 0 else None,
        "probability": clean(prob), "account_elasticity": clean(fit["pooled"].iloc[0]), "rows": rows,
        "history_end": end.date().isoformat(), "new_customers_note": _few_new_customers(recent, rows, key) if ok else None,
        "left_out": int(recent[recent["ad_spend"] > 0][key].nunique() - len(g)),
        "method": ("Regressão de Poisson com efeito de campanha e de dia, encolhimento bayesiano da elasticidade e "
                   "otimização do retorno marginal com verba total constante."),
    }
