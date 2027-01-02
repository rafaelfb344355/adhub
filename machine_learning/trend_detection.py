"""Detecção de desgaste: piora gradual de uma campanha ao longo de várias semanas.

O detector de anomalias compara cada período com os 8 anteriores. Se a campanha piora um pouco por
semana, a referência piora junto: no criativo cansado do gabarito, CTR, ROAS e receita não disparam,
só o CPA, semanas depois do início. Aqui a pergunta é outra: nas últimas semanas, a métrica cai de
forma consistente? A resposta diz desde quando e qual métrica puxou.

Método:
1. Série semanal de CTR, taxa de conversão e CPC por campanha (só semanas completas).
2. Desconto da sazonalidade: cada valor é dividido pela mediana das OUTRAS campanhas na mesma semana.
   Se todas caem juntas em janeiro, a razão não muda e não há alerta.
3. Teste de Mann-Kendall (não paramétrico, unilateral no sentido ruim) sobre as últimas WINDOW semanas.
4. Tamanho do efeito pela inclinação de Theil-Sen, resistente a uma semana atípica.
5. Correção de Benjamini-Hochberg, porque são muitos testes ao mesmo tempo (campanhas x métricas).

O teste roda no fim de cada uma das últimas SCAN semanas. Uma campanha que caiu e ficou no fundo não
"normalizou": ela continua listada enquanto o nível atual estiver MIN_CHANGE pior que o do início da
queda. Só há alerta com significância E queda relevante. A métrica que piorou indica a causa provável.
Limite: o teste supõe semanas independentes; com autocorrelação forte o p-valor fica otimista. Por
isso o valor de MIN_CHANGE também é exigido e a taxa de alarme falso é medida por simulação em
scripts/avaliar_modelos.py.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import norm

from machine_learning.common import clean, pt

WINDOW = 10                # semanas completas avaliadas
MIN_WEEKS = 8              # mínimo de semanas com dados dentro da janela
SCAN = 16                  # fins de janela avaliados, do mais antigo ao atual
MIN_PEERS = 3              # outras campanhas necessárias para descontar a sazonalidade
FDR = 0.05
MIN_CHANGE = 0.30          # piora acumulada mínima na janela
MIN_CLICKS = 100           # mediana semanal na primeira metade da janela
MIN_CONVERSIONS = 10
METRICS = {
    # métrica: (rótulo, sentido ruim, causa provável, ação). São hipóteses: o AdHub não importa frequência nem alcance.
    "ctr": ("CTR", -1, "queda de CTR, que pode ser desgaste do criativo",
            "Confira a frequência na plataforma: se estiver alta, troque o criativo e renove o público. "
            "Não aumente a verba até o CTR voltar a subir."),
    "conv_rate": ("Taxa de conversão", -1, "página, oferta, estoque ou rastreamento",
                  "Confira a página de destino, o preço, o estoque e o rastreamento de conversões."),
    "cpc": ("CPC", 1, "mais concorrência no leilão",
            "Revise lances, palavras-chave e horários; compare com o CPC das outras campanhas."),
}


def mann_kendall(y: np.ndarray, direction: int) -> float:
    """p-valor unilateral da tendência no sentido `direction` (+1 alta, -1 queda), com correção de empates."""
    n = len(y)
    i, j = np.triu_indices(n, 1)
    s = np.sign(y[j] - y[i]).sum() * direction
    _, ties = np.unique(y, return_counts=True)
    var = (n * (n - 1) * (2 * n + 5) - (ties * (ties - 1) * (2 * ties + 5)).sum()) / 18
    if var <= 0 or s <= 0:
        return 1.0
    return float(norm.sf((s - 1) / np.sqrt(var)))


def theil_sen(x: np.ndarray, y: np.ndarray) -> float:
    """Mediana das inclinações entre todos os pares de pontos."""
    i, j = np.triu_indices(len(x), 1)
    return float(np.median((y[j] - y[i]) / (x[j] - x[i])))


def benjamini_hochberg(p: np.ndarray, q: float) -> np.ndarray:
    """Máscara dos testes aceitos controlando a taxa de descobertas falsas em q."""
    if not len(p):
        return np.zeros(0, dtype=bool)
    order = np.argsort(p)
    passed = p[order] <= q * np.arange(1, len(p) + 1) / len(p)
    keep = np.zeros(len(p), dtype=bool)
    if passed.any():
        keep[order[:np.nonzero(passed)[0].max() + 1]] = True
    return keep


def _weekly(df: pd.DataFrame, key: str) -> pd.DataFrame:
    first, last = df["date"].min().normalize(), df["date"].max().normalize()
    week = df["date"].dt.to_period("W")
    g = df.assign(_week=week).groupby([key, "_week"])[["ad_spend", "clicks", "impressions", "conversions"]].sum(min_count=1).reset_index()
    g = g[(g["_week"].dt.start_time >= first) & (g["_week"].dt.end_time.dt.normalize() <= last)]
    with np.errstate(divide="ignore", invalid="ignore"):
        g["ctr"] = (g["clicks"] / g["impressions"] * 100).where(g["impressions"] > 0)
        g["conv_rate"] = (g["conversions"] / g["clicks"] * 100).where(g["clicks"] > 0)
        g["cpc"] = (g["ad_spend"] / g["clicks"]).where(g["clicks"] > 0)
    return g


def _onset(y: np.ndarray) -> int:
    """Posição em que a piora começa: melhor ajuste de 'nível constante e depois reta' (a janela pode
    começar semanas antes do problema)."""
    t, ok = np.arange(len(y), dtype=float), ~np.isnan(y)
    best, where = np.inf, 0
    for k in range(len(y) - 2):
        X = np.column_stack([np.ones(ok.sum()), np.maximum(0, t[ok] - k)])
        coef = np.linalg.lstsq(X, y[ok], rcond=None)[0]
        sse = float(((y[ok] - X @ coef) ** 2).sum())
        if sse < best - 1e-12:
            best, where = sse, k
    return where


def _scan(end: int, logs: dict, rel: dict, clicks: np.ndarray, conv: np.ndarray) -> list[dict]:
    """Testes da janela que termina na posição `end` (inclusive); devolve só os aceitos."""
    sl = slice(max(0, end - WINDOW + 1), end + 1)
    n = sl.stop - sl.start
    half = n // 2
    tests = []
    with np.errstate(invalid="ignore"):
        vol_clicks = pd.DataFrame(clicks[sl][:half]).median().to_numpy()
        vol_conv = pd.DataFrame(conv[sl][:half]).median().to_numpy()
    for metric, (_, bad, _, _) in METRICS.items():
        for c in range(clicks.shape[1]):
            # volume medido no começo da janela: quem caiu até quase zero não escapa da avaliação
            if not vol_clicks[c] >= MIN_CLICKS or (metric == "conv_rate" and not vol_conv[c] >= MIN_CONVERSIONS):
                continue
            y = rel[metric][sl, c]
            x = np.flatnonzero(~np.isnan(y))
            if len(x) < MIN_WEEKS:
                continue
            change = float(np.exp(theil_sen(x, y[x]) * (x[-1] - x[0])) - 1)
            tests.append({"col": c, "metric": metric, "p": mann_kendall(y[x], bad), "change": change, "bad": bad, "weeks": len(x),
                          "rel_start": float(np.median(y[x][:3])), "start": float(np.exp(np.nanmedian(logs[metric][sl, c][x][:3]))),
                          "from": sl.start, "to": end})
    accepted = benjamini_hochberg(np.array([t["p"] for t in tests]), FDR)
    return [t for t, ok in zip(tests, accepted) if ok and t["change"] * t["bad"] >= MIN_CHANGE]


def describe(item: dict) -> str:
    """Frase com os números: 'CTR de 0,94% para 0,32% desde 01/09/2025 (-65% em relação às outras campanhas)'."""
    unit = (lambda v: f"{pt(v, 2)}%") if item["metric"] in ("ctr", "conv_rate") else (lambda v: pt(v, 2))
    d = "/".join(reversed(item["since"].split("-")))
    rel = "em relação às outras campanhas" if item["season_adjusted"] else "na janela"
    text = (f"{item['metric_label']} de {unit(item['value_start'])} para {unit(item['value_end'])} desde {d} "
            f"({'+' if item['change_pct'] > 0 else ''}{pt(item['change_pct'], 0)}% {rel}).")
    for o in item.get("others", []):
        text += f" {o['metric_label']}: {'+' if o['change_pct'] > 0 else ''}{pt(o['change_pct'], 0)}%."
    return text


def by_scope(items: list[dict]) -> list[dict]:
    """Uma entrada por campanha: a métrica principal (na ordem de METRICS) e as demais em 'others'."""
    groups: dict[str, list[dict]] = {}
    for i in items:
        groups.setdefault(i["scope"], []).append(i)
    order = list(METRICS)
    out = []
    for parts in groups.values():
        parts = sorted(parts, key=lambda i: order.index(i["metric"]))
        out.append({**parts[0], "others": parts[1:]})
    return out


def detect(df: pd.DataFrame, key: str = "campaign") -> dict:
    """Campanhas em desgaste: piora gradual detectada e ainda não recuperada. `df` já traz a coluna `key`."""
    weekly = _weekly(df, key)
    weeks = sorted(weekly["_week"].unique())[-(WINDOW + SCAN - 1):]
    if len(weeks) < MIN_WEEKS:
        return {"status": "insufficient", "items": [],
                "message": f"São necessárias {MIN_WEEKS} semanas completas; há {len(weeks)}."}
    weekly = weekly[weekly["_week"].isin(weeks)]
    table = lambda col: weekly.pivot(index="_week", columns=key, values=col).reindex(weeks)
    clicks, conv = table("clicks"), table("conversions")
    # Com centenas de campanhas pequenas, só as que têm volume em alguma metade de janela são comparadas.
    enough = clicks.rolling(WINDOW // 2, min_periods=1).median().max() >= MIN_CLICKS
    enough &= clicks.notna().sum() >= MIN_WEEKS
    names = list(clicks.columns[enough])
    clicks, conv = clicks[names], conv[names]
    if not names:
        return {"status": "ok", "items": [], "weeks": len(weeks), "message": "Nenhuma campanha tem volume semanal suficiente para avaliar tendência."}
    logs, rel, adjusted = {}, {}, {}
    for metric in METRICS:
        t = table(metric).reindex(columns=names)
        y = np.log(t.where(t > 0))
        centered = y - y.median()                              # cada campanha em relação ao próprio nível
        peers = pd.DataFrame({c: centered.drop(columns=c).median(axis=1) for c in names})
        adjusted[metric] = {c: bool((y.drop(columns=c).notna().sum(axis=1) >= MIN_PEERS).all()) for c in names}
        base = peers.fillna(0.0).to_numpy() * np.array([adjusted[metric][c] for c in names], dtype=float)
        logs[metric], rel[metric] = y.to_numpy(), y.to_numpy() - base
    found: dict[tuple, dict] = {}
    for end in range(max(MIN_WEEKS, min(WINDOW, len(weeks))) - 1, len(weeks)):
        for t in _scan(end, logs, rel, clicks.to_numpy(float), conv.to_numpy(float)):
            first = found.get((t["col"], t["metric"]))
            found[(t["col"], t["metric"])] = {**t, "first": first["first"] if first else end,
                                              **({k: first[k] for k in ("rel_start", "start", "from")} if first else {})}
    items = []
    for (c, metric), t in found.items():
        recent = rel[metric][-3:, c]
        if np.isnan(recent).all():
            continue                                           # campanha parada: não há o que corrigir agora
        gap = float(np.exp(np.nanmedian(recent) - t["rel_start"]) - 1)
        if gap * t["bad"] < MIN_CHANGE:
            continue                                           # recuperou
        label, _, cause, action = METRICS[metric]
        since = t["from"] + _onset(rel[metric][t["from"]:t["first"] + 1, c])
        items.append({"scope": str(names[c]), "metric": metric, "metric_label": label, "change_pct": clean(gap * 100),
                      "value_start": clean(t["start"]), "value_end": clean(np.exp(np.nanmedian(logs[metric][-3:, c]))),
                      "p_value": clean(t["p"]), "season_adjusted": adjusted[metric][names[c]], "cause": cause, "action": action,
                      "since": weeks[since].start_time.date().isoformat(), "detected": weeks[t["first"]].end_time.date().isoformat(),
                      "still_moving": t["to"] == len(weeks) - 1})
    items.sort(key=lambda i: -abs(i["change_pct"]))
    return {"status": "ok", "items": items, "weeks": len(weeks),
            "period": {"start": weeks[0].start_time.date().isoformat(), "end": weeks[-1].end_time.date().isoformat()},
            "method": (f"Mann-Kendall em janelas de {WINDOW} semanas completas, descontada a mediana das outras campanhas, "
                       f"com correção para múltiplos testes e piora mínima de {MIN_CHANGE:.0%}.")}
