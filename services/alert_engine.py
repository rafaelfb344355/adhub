"""Motor de alertas: identifica problemas (já ocorridos), riscos (projeções) e oportunidades.

Cada regra é uma função pura sobre os dados do workspace (já convertidos para a moeda
principal) e devolve "achados" com: categoria, entidade, métrica, valor atual, referência,
impacto estimado, prioridade, recomendação e evidência. A persistência, a deduplicação, o
cooldown e a resolução automática ficam em services/alert_service.py.

Janela: últimos N dias dos dados (padrão 30) comparados aos N dias anteriores. "Últimos dias
dos dados" porque as bases importadas costumam ser históricas.

Prejuízo realizado x risco: uma campanha cuja receita já ficou abaixo do investimento é
"problema". Uma projeção da previsão diária (ex.: ROAS abaixo de 1 nos próximos 30 dias) é
"risco" e diz isso no texto — nunca é apresentada como prejuízo confirmado.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from machine_learning import trend_detection
from machine_learning.anomaly_detection import calendar_event
from services import finance_service, metrics
from services.segments import add_campaign_key

PRIORITY_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}
PRIORITY_LABEL = {"low": "Baixa", "medium": "Média", "high": "Alta", "critical": "Crítica"}

# categoria: (tipo, limiar padrão, prioridade padrão, cooldown padrão em horas, rótulo, explicação do limiar)
CATEGORIES = {
    "media_loss":          ("problem", 0.0, "high", 72, "Prejuízo nos anúncios", "ROI de mídia abaixo de (%). Com custo dos produtos, avisa também se a margem não pagar os anúncios"),
    "spend_up_no_revenue": ("problem", 20.0, "medium", 72, "Investimento sobe sem a receita acompanhar", "Alta mínima do investimento (%)"),
    "goal_breach":         ("problem", None, "high", 24, "Meta fora da faixa", "Usa as metas cadastradas"),
    "cac_rising":          ("problem", 25.0, "medium", 72, "CAC em alta", "Alta mínima do CAC (%)"),
    "conversions_drop":    ("problem", 30.0, "high", 72, "Queda de conversões", "Queda mínima (%)"),
    "revenue_drop":        ("problem", 25.0, "high", 72, "Queda de receita", "Queda mínima (%)"),
    "high_spend_low_return": ("problem", 10.0, "medium", 168, "Gasto alto com retorno baixo", "Participação mínima no investimento (%)"),
    "spend_no_results":    ("problem", 1.0, "high", 72, "Investimento sem conversões", "Investimento mínimo (% do total) para alertar"),
    "below_history":       ("problem", 30.0, "medium", 168, "Abaixo da média histórica", "ROAS abaixo da própria média em (%)"),
    "fatigue":             ("problem", 30.0, "high", 168, "Campanha perdendo força", "Piora gradual mínima (%)"),
    "anomaly":             ("problem", None, "medium", 48, "Anomalia detectada", "Usa o detector de anomalias"),
    "future_risk":         ("risk", 15.0, "high", 72, "Risco nos próximos 30 dias", "Queda projetada mínima da receita (%)"),
    "scale_potential":     ("opportunity", 30.0, "medium", 168, "Potencial de escala", "ROAS acima da média da conta em (%)"),
    "cpa_reduction":       ("opportunity", 15.0, "low", 168, "CPA em queda", "Redução mínima do CPA (%)"),
    "conversions_growth":  ("opportunity", 15.0, "low", 168, "Conversões crescendo de forma consistente", "Alta mínima (%)"),
    "revenue_growth":      ("opportunity", 20.0, "low", 168, "Receita em alta", "Alta mínima (%)"),
    "budget_reallocation": ("opportunity", None, "medium", 168, "Redistribuição de orçamento", "Usa a classificação de campanhas"),
}
MIN_CONVERSIONS = 20          # abaixo disso, CPA/ROAS de uma campanha são ruído
WINDOWS = (7, 14, 30)


@dataclass
class Finding:
    category: str
    entity_type: str
    entity: str
    metric: str
    title: str
    current: float | None
    reference: float | None
    reference_label: str
    recommendation: str
    evidence: str
    impact: float | None = None
    impact_text: str | None = None
    priority: str | None = None
    confidence: str | None = None
    extra: dict = field(default_factory=dict)

    @property
    def kind(self) -> str:
        return CATEGORIES[self.category][0]

    @property
    def fingerprint(self) -> str:
        return f"{self.category}|{self.entity_type}|{self.entity}|{self.metric}"[:200]


def _fmt(v, cur=None, digits=2):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "—"
    s = f"{v:,.{digits}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{metrics.symbol(cur)} {s}" if cur else s


def _confidence(conversions: float | None) -> str:
    c = conversions or 0
    return "alta" if c >= 100 else "média" if c >= MIN_CONVERSIONS else "baixa"


def _pct(now, prev):
    return metrics.pct_change(now, prev)


def _agg(df: pd.DataFrame) -> dict:
    a = metrics.aggregate(df)
    nc = df[df["new_customers"].notna()] if "new_customers" in df else df.iloc[0:0]
    a["cac"] = (nc["ad_spend"].sum() / nc["new_customers"].sum()) if len(nc) and nc["new_customers"].sum() > 0 else None
    a["roi"] = ((a["revenue"] - a["ad_spend"]) / a["ad_spend"] * 100) if a["revenue"] is not None and a["ad_spend"] else None
    return a


# Regras que comparam a janela atual com a anterior: uma data forte do varejo em uma das janelas
# explica parte da variação (ex.: dezembro comparado com a janela da Black Friday).
SEASONAL_SENSITIVE = {"spend_up_no_revenue", "conversions_drop", "revenue_drop", "cac_rising",
                      "revenue_growth", "conversions_growth", "cpa_reduction"}


# Alertas de campanha que julgam o retorno: uma falha de medição na janela contamina todos eles.
JUDGES_RETURN = {"media_loss", "spend_up_no_revenue", "cac_rising", "conversions_drop", "revenue_drop", "high_spend_low_return",
                 "spend_no_results", "below_history"}


def _seasonal_note(prev_start, prev_end, cur_start, cur_end) -> str | None:
    prev_ev, cur_ev = calendar_event(prev_start, prev_end), calendar_event(cur_start, cur_end)
    if not prev_ev and not cur_ev:
        return None
    parts = []
    if prev_ev:
        parts.append(f"a janela anterior inclui {prev_ev}")
    if cur_ev and cur_ev != prev_ev:
        parts.append(f"a janela atual inclui {cur_ev}")
    return "Atenção: " + " e ".join(parts) + "; parte da variação é sazonal. Compare com o mesmo período do ano anterior."


def _media_loss(etype: str, name: str, label: str, now: dict, part: pd.DataFrame, min_roi: float, W: int, currency: str) -> Finding | None:
    """Campanha (ou conta) que perdeu dinheiro na janela. Com custo dos produtos, o empate não é ROAS 1x: com margem
    de 55% é 1,82x, e entre um e outro a campanha vende e perde. As contas são as da tela Rentabilidade: sem custo
    em boa parte da receita não há sobra nem ROAS de equilíbrio, e vale a regra do ROI."""
    fin = finance_service.compute(part)
    left, breakeven = fin["after_media"], fin["breakeven_roas"]
    covered, roas = fin["coverage"].get("gross_revenue_pct"), fin["coverage"].get("gross_roas")
    whole = covered is None or covered >= 99.5
    if left is not None and left < 0:
        need = f" Para empatar, precisa de ROAS de {_fmt(breakeven)}x e está em {_fmt(roas)}x." if breakeven else ""
        rest = "" if whole else f" O cálculo usa {covered:.0f}% da receita, a parte que tem custo dos produtos."
        return Finding("media_loss", etype, name, "roas", f"Prejuízo {label}", roas, breakeven, "ROAS para empatar",
                       "Reduza a verba ou reveja preço, oferta e público até o ROAS passar do ponto de empate.",
                       f"Nos últimos {W} dias, {'a conta' if etype == 'account' else 'esta campanha'} perdeu {_fmt(-left, currency)}: a margem dos "
                       f"produtos não pagou os anúncios.{need}{rest} O valor é antes de taxas, frete e impostos.",
                       impact=left, impact_text="sobra depois do custo dos produtos e dos anúncios")
    if now["roi"] >= min_roi:
        return None
    known = (f"Depois do custo dos produtos e dos anúncios sobraram {_fmt(left, currency)}." if left is not None and whole else
             "É prejuízo sobre a mídia já realizado; " + ("sem custos dos produtos" if not covered else
             f"com custo dos produtos em só {covered:.0f}% da receita") + ", o lucro real não é conhecido.")
    return Finding("media_loss", etype, name, "roi", f"Receita abaixo do investimento {label}", now["roi"], min_roi, "ROI de mídia mínimo (%)",
                   "Reduza ou pause o investimento e revise público, oferta e página; compare com campanhas de ROAS acima de 1x.",
                   f"Nos últimos {W} dias: receita {_fmt(now['revenue'], currency)} contra investimento {_fmt(now['ad_spend'], currency)} "
                   f"(ROAS {_fmt(now['roas'])}x). {known}", impact=now["revenue"] - now["ad_spend"], impact_text="receita menos investimento no período")


def _same_period_last_year(df: pd.DataFrame, end: pd.Timestamp, days: int) -> float | None:
    """Receita dos `days` dias seguintes a `end`, um ano antes; None se os dados não cobrem o período inteiro."""
    start = end + pd.Timedelta(days=1) - pd.DateOffset(years=1)
    part = df[(df["date"] >= start) & (df["date"] < start + pd.Timedelta(days=days))]
    if df["date"].min() > start or part.empty or part["revenue"].isna().all():
        return None
    return float(part["revenue"].sum())


FOLLOWS_ACCOUNT_PP = 10.0      # pontos percentuais além da conta para a campanha merecer alerta próprio


def _drop_followers(findings: list, now: dict, prev: dict | None, seasonal_note: str | None, campaigns: int) -> list:
    """Tira quedas de campanha que só acompanham a conta inteira.

    Depois da Black Friday todas as campanhas caem juntas, e um alerta por campanha esconde os problemas
    de verdade. A campanha só gera alerta próprio se cair bem mais que a conta. Vale quando a conta já tem
    o mesmo alerta ou quando a janela pega uma data forte do varejo."""
    if prev is None or campaigns < 3:
        return findings
    on_account = {f.category for f in findings if f.entity_type == "account"}
    out = []
    for f in findings:
        if f.category in ("revenue_drop", "conversions_drop") and f.entity_type == "campaign" and (seasonal_note or f.category in on_account):
            account, own = _pct(now[f.metric], prev[f.metric]), _pct(f.current, f.reference)
            if account is not None and own is not None and account < 0 and own > account - FOLLOWS_ACCOUNT_PP:
                continue
        out.append(f)
    return out


def evaluate(df: pd.DataFrame, cfg: dict, currency: str, extras: dict | None = None) -> tuple[list[Finding], dict]:
    """Roda todas as regras ativas. cfg: {categoria: {"enabled", "threshold", "severity"}} + "window_days"."""
    extras = extras or {}
    if df.empty:
        return [], {"message": "Sem dados."}
    W = int(cfg.get("window_days", 30))
    end = df["date"].max().normalize()
    start = end - pd.Timedelta(days=W - 1)
    prev_start = start - pd.Timedelta(days=W)
    df, _ = add_campaign_key(df)
    cur_df = df[df["date"] >= start]
    prev_df = df[(df["date"] >= prev_start) & (df["date"] < start)]
    hist_df = df[(df["date"] < start) & (df["date"] >= start - pd.Timedelta(days=90))]
    acc_now, acc_prev = _agg(cur_df), _agg(prev_df) if len(prev_df) else None
    total_spend = acc_now["ad_spend"] or 0
    period = {"start": start.date(), "end": end.date(), "window_days": W}
    ctx = dict(cfg=cfg, cur=currency, W=W, acc_now=acc_now, acc_prev=acc_prev, total_spend=total_spend)
    out: list[Finding] = []

    def on(cat):
        return cfg.get(cat, {}).get("enabled", True)

    def th(cat):
        v = cfg.get(cat, {}).get("threshold")
        return CATEGORIES[cat][1] if v is None else v

    seasonal_note = _seasonal_note(prev_start, start - pd.Timedelta(days=1), start, end)

    # ---- conta e campanhas: agregados da janela atual e anterior
    camp_now = {k: _agg(p) for k, p in cur_df.groupby("campaign")}
    camp_prev = {k: _agg(p) for k, p in prev_df.groupby("campaign")} if len(prev_df) else {}
    camp_hist = {k: _agg(p) for k, p in hist_df.groupby("campaign")} if len(hist_df) else {}
    min_spend = total_spend * 0.01
    scopes = [("account", "Conta inteira", acc_now, acc_prev)] + [
        ("campaign", k, v, camp_prev.get(k)) for k, v in camp_now.items() if (v["ad_spend"] or 0) >= min_spend]

    for etype, name, now, prev in scopes:
        label = "na conta" if etype == "account" else f"na campanha {name}"
        # Prejuízo já realizado: a receita não pagou a mídia ou, quando há custo dos produtos, a margem não pagou
        if on("media_loss") and now["roi"] is not None and now["revenue"] is not None:
            loss = _media_loss(etype, name, label, now, cur_df if etype == "account" else cur_df[cur_df["campaign"] == name],
                               th("media_loss"), W, currency)
            if loss:
                loss.priority = "critical" if total_spend and -loss.impact > 0.1 * total_spend else None
                out.append(loss)
        if prev is None:
            continue
        sp_ch, rev_ch = _pct(now["ad_spend"], prev["ad_spend"]), _pct(now["revenue"], prev["revenue"])
        if on("spend_up_no_revenue") and sp_ch is not None and rev_ch is not None and sp_ch >= th("spend_up_no_revenue") \
                and rev_ch < sp_ch / 2 and prev["roas"]:
            lost = (now["ad_spend"] * prev["roas"]) - (now["revenue"] or 0)
            out.append(Finding("spend_up_no_revenue", etype, name, "ad_spend", f"Investimento sobe sem a receita acompanhar {label}",
                               sp_ch, rev_ch, "variação da receita (%)",
                               "Volte o orçamento ao nível anterior ou direcione o aumento para as campanhas com melhor ROAS.",
                               f"Investimento {'+' if sp_ch >= 0 else ''}{_fmt(sp_ch, digits=1)}% e receita {'+' if rev_ch >= 0 else ''}{_fmt(rev_ch, digits=1)}% "
                               f"vs. os {W} dias anteriores. ROAS caiu de {_fmt(prev['roas'])}x para {_fmt(now['roas'])}x.",
                               impact=-max(lost, 0), impact_text="receita a menos em relação ao ROAS anterior"))
        cac_ch = _pct(now["cac"], prev["cac"])
        if on("cac_rising") and cac_ch is not None and cac_ch >= th("cac_rising"):
            out.append(Finding("cac_rising", etype, name, "cac", f"CAC em alta {label}", now["cac"], prev["cac"], f"CAC dos {W} dias anteriores",
                               "Revise segmentação e criativos voltados a novos clientes; confira se o aumento vem de remarketing contado como aquisição.",
                               f"CAC de {_fmt(now['cac'], currency)} contra {_fmt(prev['cac'], currency)} (+{_fmt(cac_ch, digits=1)}%).",
                               impact=-(now["cac"] - prev["cac"]) * (cur_df.loc[cur_df["campaign"] == name, "new_customers"].sum()
                                                                     if etype == "campaign" else cur_df["new_customers"].sum()),
                               impact_text="custo a mais pelos novos clientes do período"))
        conv_ch = _pct(now["conversions"], prev["conversions"])
        if on("conversions_drop") and conv_ch is not None and conv_ch <= -th("conversions_drop") and (prev["conversions"] or 0) >= MIN_CONVERSIONS:
            out.append(Finding("conversions_drop", etype, name, "conversions", f"Queda de conversões {label}", now["conversions"], prev["conversions"],
                               f"conversões dos {W} dias anteriores",
                               "Verifique rastreamento de conversões, mudanças no site e campanhas pausadas no período.",
                               f"{_fmt(now['conversions'], digits=0)} conversões contra {_fmt(prev['conversions'], digits=0)} ({_fmt(conv_ch, digits=1)}%).",
                               impact=((now["conversions"] - prev["conversions"]) * (prev["revenue"] / prev["conversions"]))
                               if prev["revenue"] and prev["conversions"] else None,
                               impact_text="receita equivalente às conversões perdidas (ticket anterior)"))
        if on("revenue_drop") and rev_ch is not None and rev_ch <= -th("revenue_drop") and (prev["revenue"] or 0) > 0:
            out.append(Finding("revenue_drop", etype, name, "revenue", f"Queda de receita {label}", now["revenue"], prev["revenue"],
                               f"receita dos {W} dias anteriores",
                               "Identifique quais campanhas e plataformas puxaram a queda (Detalhamento) e se o investimento caiu junto.",
                               f"Receita {_fmt(rev_ch, digits=1)}% vs. os {W} dias anteriores.",
                               impact=now["revenue"] - prev["revenue"], impact_text="variação da receita"))
        if etype == "campaign":
            cpa_ch = _pct(now["cpa"], prev["cpa"])
            if on("cpa_reduction") and cpa_ch is not None and cpa_ch <= -th("cpa_reduction") and (now["conversions"] or 0) >= MIN_CONVERSIONS:
                out.append(Finding("cpa_reduction", etype, name, "cpa", f"CPA em queda na campanha {name}", now["cpa"], prev["cpa"],
                                   f"CPA dos {W} dias anteriores",
                                   "Teste aumentar o orçamento aos poucos (10–20%) enquanto o CPA se mantiver.",
                                   f"CPA de {_fmt(now['cpa'], currency)} contra {_fmt(prev['cpa'], currency)} ({_fmt(cpa_ch, digits=1)}%).",
                                   impact=(prev["cpa"] - now["cpa"]) * now["conversions"], impact_text="economia nas conversões do período",
                                   confidence=_confidence(now["conversions"])))
            if on("revenue_growth") and rev_ch is not None and rev_ch >= th("revenue_growth") and (now["roas"] or 0) >= (acc_now["roas"] or 0):
                out.append(Finding("revenue_growth", etype, name, "revenue", f"Receita em alta na campanha {name}", now["revenue"], prev["revenue"],
                                   f"receita dos {W} dias anteriores",
                                   "Entenda o que mudou (criativo, público, oferta) e replique nas campanhas parecidas.",
                                   f"Receita +{_fmt(rev_ch, digits=1)}% com ROAS de {_fmt(now['roas'])}x.",
                                   impact=now["revenue"] - prev["revenue"], impact_text="receita adicional vs. período anterior",
                                   confidence=_confidence(now["conversions"])))

    # ---- campanhas: comparações com a conta e com a própria história
    acc_roas = acc_now["roas"]
    for name, now in camp_now.items():
        share = (now["ad_spend"] or 0) / total_spend * 100 if total_spend else 0
        if on("high_spend_low_return") and acc_roas and now["roas"] is not None and share >= th("high_spend_low_return") \
                and now["roas"] < acc_roas * 0.6:
            out.append(Finding("high_spend_low_return", "campaign", name, "roas", f"Gasto alto com retorno baixo: {name}", now["roas"], acc_roas,
                               "ROAS da conta", "Reduza a verba desta campanha e realoque para as de melhor ROAS; revise criativos e público.",
                               f"Consome {_fmt(share, digits=1)}% do investimento com ROAS {_fmt(now['roas'])}x (conta: {_fmt(acc_roas)}x).",
                               impact=-(acc_roas - now["roas"]) * now["ad_spend"], impact_text="receita a menos vs. ROAS médio da conta"))
        if on("spend_no_results") and "conversions" in cur_df and cur_df["conversions"].notna().any() \
                and now["conversions"] == 0 and share >= th("spend_no_results"):
            out.append(Finding("spend_no_results", "campaign", name, "conversions", f"Investimento sem conversões: {name}", 0, None,
                               "conversões no período", "Pause ou revise a campanha: confira rastreamento, segmentação e página de destino.",
                               f"{_fmt(now['ad_spend'], currency)} investidos nos últimos {W} dias sem nenhuma conversão registrada.",
                               impact=-(now["ad_spend"] or 0), impact_text="investimento sem conversão no período"))
        hist = camp_hist.get(name)
        if on("below_history") and hist and hist["roas"] and now["roas"] is not None and (now["conversions"] or 0) >= MIN_CONVERSIONS \
                and now["roas"] < hist["roas"] * (1 - th("below_history") / 100):
            out.append(Finding("below_history", "campaign", name, "roas", f"Abaixo da média histórica: {name}", now["roas"], hist["roas"],
                               "ROAS médio dos 90 dias anteriores", "Compare criativos e públicos atuais com o período em que a campanha rendia mais.",
                               f"ROAS de {_fmt(now['roas'])}x contra {_fmt(hist['roas'])}x na média dos 90 dias anteriores.",
                               impact=-(hist["roas"] - now["roas"]) * now["ad_spend"], impact_text="receita a menos vs. a própria média"))
        if on("scale_potential") and acc_roas and now["roas"] is not None and (now["conversions"] or 0) >= MIN_CONVERSIONS \
                and now["roas"] >= acc_roas * (1 + th("scale_potential") / 100) and share < 15:
            extra_spend = 0.2 * now["ad_spend"]
            gain = extra_spend * (now["roas"] * 0.7 - 1)          # retorno marginal suposto em 70% do médio
            out.append(Finding("scale_potential", "campaign", name, "roas", f"Potencial de escala: {name}", now["roas"], acc_roas, "ROAS da conta",
                               "Aumente o orçamento em 10–20% por vez e acompanhe se o ROAS se mantém antes do próximo aumento.",
                               f"ROAS de {_fmt(now['roas'])}x ({_fmt((now['roas'] / acc_roas - 1) * 100, digits=0)}% acima da conta) com só "
                               f"{_fmt(share, digits=1)}% do investimento e {_fmt(now['conversions'], digits=0)} conversões.",
                               impact=gain, impact_text="resultado adicional estimado com +20% de verba (retorno marginal suposto em 70% do atual)",
                               confidence=_confidence(now["conversions"])))

    # ---- conversões crescendo de forma consistente (3 blocos seguidos em alta)
    if on("conversions_growth") and cur_df["conversions"].notna().any():
        blocks = [cur_df[(cur_df["date"] >= start + pd.Timedelta(days=i * W // 3)) &
                         (cur_df["date"] < start + pd.Timedelta(days=(i + 1) * W // 3))]["conversions"].sum() for i in range(3)]
        growth = _pct(acc_now["conversions"], acc_prev["conversions"]) if acc_prev else None
        if growth is not None and growth >= th("conversions_growth") and blocks[0] < blocks[1] < blocks[2]:
            out.append(Finding("conversions_growth", "account", "Conta inteira", "conversions", "Conversões crescendo de forma consistente",
                               acc_now["conversions"], acc_prev["conversions"], f"conversões dos {W} dias anteriores",
                               "Garanta orçamento para não limitar as campanhas que puxam o crescimento.",
                               f"+{_fmt(growth, digits=1)}% vs. período anterior, em alta nos três terços da janela.",
                               confidence=_confidence(acc_now["conversions"])))

    # ---- metas, anomalias, previsão e redistribuição vêm de outros módulos
    for g in extras.get("goals", []):
        if on("goal_breach") and g["status"] == "breach":
            out.append(Finding("goal_breach", "platform" if g["platform"] else "account", g["scope"], g["metric"],
                               f"Meta fora da faixa: {g['metric_label']} ({g['scope']})", g["actual"], g["value"], "meta cadastrada",
                               "Revise as campanhas com pior desempenho nesse escopo ou ajuste a meta se ela não refletir a estratégia atual.",
                               f"Avaliada em {extras.get('goals_period', 'último mês completo')}."))
    for a in extras.get("anomalies", []):
        etype = a.get("entity_type") or ("platform" if a["scope"] != "Total da conta" else "account")
        t = a.get("tracking")
        if on("anomaly") and t:
            if any(f.category == "anomaly" and f.entity == a["scope"] and f.metric == "conversions" for f in out):
                continue                             # CPA, ROAS e receita da mesma falha: um alerta só
            out.append(Finding("anomaly", etype, a["scope"], "conversions", f"Possível falha no rastreamento: {a['scope']}, {a['period']['label']}",
                               t["conversions"], t["expected_conversions"], "Conversões esperadas pelo histórico", a["action"],
                               f"Conversões {_fmt(_pct(t['conversions'], t['expected_conversions']), digits=0)}% e cliques "
                               f"{'+' if t['clicks_change_pct'] >= 0 else ''}{_fmt(t['clicks_change_pct'], digits=0)}% em relação às semanas anteriores.",
                               impact=t["revenue_gap"], impact_text="receita abaixo do esperado; pode ser venda que não foi registrada", priority="high"))
        elif on("anomaly"):
            out.append(Finding("anomaly", etype, a["scope"], a["metric"],
                               f"{a['metric_label']} em {a['kind']} ({a['scope']}, {a['period']['label']})", a["value"], a["expected"],
                               "valor esperado pelo histórico", a["action"],
                               f"Desvio robusto z = {_fmt(a['z'], digits=1)}" + (" · confirmado por dois métodos" if a.get("confirmed") else ""),
                               impact=a.get("impact"), impact_text=a.get("impact_text"),
                               priority="high" if a.get("severity") == "alta" else None))
    for i in extras.get("fatigue", []):
        if on("fatigue") and abs(i["change_pct"]) >= th("fatigue"):
            out.append(Finding("fatigue", "campaign", i["scope"], i["metric"], f"{i['scope']} vem perdendo força", i["value_end"], i["value_start"],
                               f"{i['metric_label']} no início da piora", f"Causa provável: {i['cause']}. {i['action']}",
                               trend_detection.describe(i) + " A piora é sustentada, não uma oscilação de uma semana.",
                               confidence="alta" if i["season_adjusted"] else "média"))
    fc = extras.get("forecast")
    if on("future_risk") and fc and fc.get("status") == "ok":
        rev = fc["targets"].get("revenue", {})
        der = fc.get("derived", {})
        if rev.get("status") == "ok" and rev.get("change_pct") is not None and rev["change_pct"] <= -th("future_risk"):
            last_year = _same_period_last_year(df, end, 30)
            yoy = _pct(rev["total"], last_year)
            event = calendar_event(end - pd.Timedelta(days=29), end) if yoy is None else None
            context = (f" Em relação ao mesmo período do ano anterior ({_fmt(last_year, currency, 0)}), são {_fmt(yoy, digits=1)}%." if yoy is not None else
                       f" Atenção: os últimos 30 dias incluem {event}; parte da queda é esperada nesta época e não há dados do ano anterior para comparar."
                       if event else "")
            if yoy is None or yoy < 0:               # cai contra o mês passado, mas não contra o ano anterior: é a época do ano
                out.append(Finding("future_risk", "account", "Conta inteira", "revenue", "Risco de queda de receita nos próximos 30 dias",
                                   rev["total"], rev["previous_period"], "Receita dos últimos 30 dias",
                                   "Risco projetado, não prejuízo confirmado. Revise orçamento e campanhas antes do período.",
                                   f"A previsão diária (modelo {rev['model_label']}) indica {_fmt(rev['change_pct'], digits=1)}% (faixa de 80%: "
                                   f"{_fmt(rev['low'], currency, 0)} a {_fmt(rev['high'], currency, 0)}). Confiabilidade {rev.get('reliability')}.{context}",
                                   impact=rev["total"] - rev["previous_period"], impact_text="variação projetada da receita",
                                   priority="medium" if event else None, confidence=rev.get("reliability")))
        if der.get("roas") is not None and der["roas"] < 1:
            out.append(Finding("future_risk", "account", "Conta inteira", "roas", "Risco de ROAS abaixo de 1x nos próximos 30 dias",
                               der["roas"], 1.0, "ROAS de equilíbrio sobre a mídia",
                               "Risco projetado: se o padrão continuar, a receita não cobrirá o investimento. Reavalie a verba das campanhas de pior retorno.",
                               "Calculado com os totais previstos de receita e investimento.", impact=der.get("media_result"),
                               impact_text="resultado sobre a mídia projetado", confidence=rev.get("reliability")))
    for r in extras.get("reallocation", []):
        if on("budget_reallocation"):
            out.append(Finding("budget_reallocation", "account", r.get("scope", "Conta inteira"), "roas", r["title"], None, None, "",
                               r["action"], r["problem"], impact=r.get("impact", {}).get("value"),
                               impact_text=r.get("impact", {}).get("text"), confidence="média"))

    for f in out:                                    # com a medição quebrada, "reduza a verba" pode ser a ordem errada
        for name, label in extras.get("tracking", {}).items():
            if f.category in JUDGES_RETURN and f.entity == name:
                f.recommendation = (f"Antes de mexer na verba, confira o rastreamento: as conversões despencaram na {label} e parte deste "
                                    f"resultado pode ser venda que não foi registrada. Se a medição estiver certa: {f.recommendation[0].lower()}{f.recommendation[1:]}")
            elif f.category == "budget_reallocation" and name in f.recommendation:
                f.recommendation += f" Antes de mexer em {name}, confira o rastreamento dela na {label}."
    out = _drop_followers(out, acc_now, acc_prev, seasonal_note, len(camp_now))
    for f in out:
        default = CATEGORIES[f.category][2]
        chosen = cfg.get(f.category, {}).get("severity")
        # A configuração sempre traz uma prioridade (a padrão, se ninguém mexeu). Só uma escolha diferente
        # da padrão substitui a prioridade calculada pela regra (ex.: prejuízo grande = crítica).
        f.priority = chosen if chosen and chosen != default else f.priority or default
        if seasonal_note and f.category in SEASONAL_SENSITIVE and f.priority == "high" and chosen in (None, default):
            f.priority = "medium"            # parte da variação é do calendário: não disputa o topo com problemas reais
    if seasonal_note:
        for f in out:
            if f.category in SEASONAL_SENSITIVE:
                f.evidence = f"{f.evidence} {seasonal_note}"
        period["seasonal_note"] = seasonal_note
    return out, period
