"""Contexto entregue ao agente: os MESMOS números do dashboard e dos modelos.

Tudo sai dos serviços que alimentam as telas (dashboard_service, details,
ml_service, recommendation_service), com os filtros ativos do usuário e
sempre do workspace_id da sessão. O agente nunca acessa o banco.

Textos vindos dos arquivos importados (nomes de campanha, países...) são
sanitizados: são dados, não instruções, e não podem fechar a tag <dados>.
"""
from __future__ import annotations

import hashlib
import json
import math
import re

import pandas as pd

from machine_learning.budget_optimizer import VALIDATION
from machine_learning.trend_detection import by_scope, describe
from services import alert_service, dashboard_service, finance_service, goals_service, metrics, ml_service, recommendation_service
from services.dashboard_service import load_context
from services.details_service import ranking
from services.filters import FilterSpec
from services.segments import add_campaign_key

MAX_TEXT = 120
PER_CLASS = 5
MAX_ANOMALIES = 10
MAX_CAMPAIGNS = 20       # maiores em investimento: ficha e série mensal
MAX_SERIES_MONTHS = 13   # permite comparar com o mesmo mês do ano anterior
MAX_ALERTS = 12
_CTRL = re.compile(r"[\x00-\x1f\x7f<>`]")


LONG_TEXT = 700          # frases montadas pelo próprio AdHub: cortar no meio tiraria a ação ou a ressalva
LONG_KEYS = {"problem", "reason", "action", "caveat", "recommendation", "evidence", "descricao", "acao", "mensagem", "legenda",
             "notas", "explicacao", "observacoes", "nota_lucro", "ressalva_clientes_novos", "validacao"}


def sanitize(value, limit: int = MAX_TEXT):
    """Limpa recursivamente: strings curtas, sem controle nem < > `, números arredondados."""
    if isinstance(value, str):
        return re.sub(r"\s+", " ", _CTRL.sub(" ", value)).strip()[:limit]
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return round(value, 4) if abs(value) < 100 else round(value, 2)
    if isinstance(value, dict):
        return {str(k): sanitize(v, LONG_TEXT if k in LONG_KEYS else MAX_TEXT) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize(v, limit) for v in value]
    return value


def _seg(rows, key):
    return [{key: r[key], "investimento": r["ad_spend"], "participacao_invest_pct": r.get("spend_share"),
             "receita": r["revenue"], "roas": r["roas"], "acos_pct": r["acos"], "cpa": r["cpa"], "ctr_pct": r["ctr"],
             "conversoes": r["conversions"]} for r in rows]


def _money_view(df, key: str) -> dict:
    """Por segmento: quanto sobra depois dos produtos e da mídia e o ROAS que empata (as contas da tela Rentabilidade).
    Se só parte da receita tem custo dos produtos, diz quanto; se for pouca, a sobra vem vazia."""
    out = {}
    for k, part in df.groupby(key):
        c = finance_service.compute(part)
        out[str(k)] = {"investimento": c["ad_spend"], "receita": c["revenue"], "roas": c["roas"], "sobra": c["after_media"],
                       "roas_de_equilibrio": c["breakeven_roas"]}
        share = c["coverage"].get("gross_revenue_pct") or 0
        if 0 < share < 99.5:
            out[str(k)]["receita_com_custo_pct"] = share
            if c["after_media"] is not None:
                out[str(k)]["roas_com_custo"] = c["coverage"].get("gross_roas")
    return out


_MARGIN = ("sobra", "roas_de_equilibrio", "receita_com_custo_pct", "roas_com_custo")


def _with_money(rows: list[dict], key: str, df, recent) -> list[dict]:
    """Junta a sobra a cada linha. `recent`: últimos 30 dias dos dados, só quando a tela não tem período escolhido."""
    total, last = _money_view(df, key), _money_view(recent, key) if recent is not None else {}
    return [{**r, **{k: v for k, v in total[r[key]].items() if k in _MARGIN},
             **({"ultimos_30_dias": last.get(r[key])} if recent is not None else {})} for r in rows]


def _campaigns(df, recent, cls: dict) -> list[dict]:
    """As maiores campanhas em investimento, com classe e sobra."""
    classes = {r["campaign"]: r for r in cls.get("rows", [])}
    platform = df.groupby("campaign")["platform"].first()
    top = sorted(metrics.group(df, "campaign"), key=lambda r: -(r["ad_spend"] or 0))[:MAX_CAMPAIGNS]
    names = [r["campaign"] for r in top]
    rows = _with_money(_seg(top, "campaign"), "campaign", df[df["campaign"].isin(names)],
                       None if recent is None else recent[recent["campaign"].isin(names)])
    out = []
    for r in rows:
        name = r.pop("campaign")
        c = classes.get(name, {})
        conf = c.get("class_confidence")
        out.append({"campanha": name, "plataforma": str(platform[name]), **r, "classe": c.get("class"),
                    "confianca_pct": conf * 100 if conf is not None else None})
    return out


def _monthly_by(df, key: str, names: list[str]) -> dict:
    """Receita, investimento, ROAS e sobra por mês de cada segmento, em listas na ordem de `meses` (cabe em menos texto)."""
    df = df[df[key].isin(names)].assign(mes=df["date"].dt.to_period("M"))
    months = sorted(df["mes"].unique())[-MAX_SERIES_MONTHS:]
    cells = {(r[key], r["mes"]): r for r in metrics.group(df, [key, "mes"])}
    left = finance_service.after_media_by(df, [df[key], df["mes"]])
    whole = lambda v: None if v is None or pd.isna(v) else round(v)
    pick = lambda n, col: [cells.get((n, m), {}).get(col) for m in months]
    return {"meses": [_mlabel(str(m)) for m in months],
            "series": [{"s": n, "receita": [whole(v) for v in pick(n, "revenue")],
                        "investimento": [whole(v) for v in pick(n, "ad_spend")],
                        "roas": [None if v is None else round(v, 2) for v in pick(n, "roas")],
                        "sobra": [whole(left.get((n, m))) for m in months]} for n in names]}


def _anomaly(a: dict) -> dict:
    out = {"s": a["scope"], "metrica": a["metric_label"], "tipo": a["kind"], "semana": a["period"]["label"],
           "inicio": a["period"]["start"], "fim": a["period"]["end"], "variacao_pct": a["change_pct"]}
    return out | ({"acao": a["action"]} if a.get("tracking") else {})


def _anomalies(anom: dict, by_campaign: dict | None) -> dict:
    if anom.get("status") != "ok":
        return {"status": anom.get("status"), "mensagem": anom.get("message")}
    negative = [a for a in anom["alerts"] if a["is_negative"]]
    out = {"granularidade": anom.get("granularity"), "metodo": anom.get("method"), "total": anom["counts"]["total"],
           "negativas": len(negative),
           "nota": "principais traz só as negativas, da mais recente para a mais antiga; as demais não indicam piora",
           "principais": [{k: a[k] for k in ("scope", "metric_label", "kind", "value", "expected", "change_pct",
                                             "is_negative", "impact", "impact_text")} | {"periodo": a["period"]["label"]}
                          for a in negative[:MAX_ANOMALIES]]}
    if by_campaign and by_campaign.get("status") == "ok":
        out["negativas_por_campanha"] = [_anomaly(a) for a in by_campaign["alerts"]
                                         if a["is_negative"] and a["scope"] != "Total da conta"][:30]
    return out


def _forecast(fc: dict) -> dict:
    if fc.get("status") not in ("ok", "partial"):
        return {"status": fc.get("status"), "mensagem": fc.get("message")}
    out = {"status": fc["status"], "meses_de_historico": fc["history_months"], "explicacao": fc.get("explanation"),
           "observacoes": fc.get("notes")}
    for key, name in (("revenue", "receita"), ("ad_spend", "investimento"), ("roas", "roas")):
        s = fc["series"].get(key, {})
        if s.get("status") != "ok":
            continue
        out[name] = {"modelo": s["model"], "tendencia": s["trend"], "faixa_de_confianca_pct": 80,
                     "total_previsto_no_periodo": sum(p["value"] for p in s["points"]) if key != "roas" else None,
                     "meses": [{"mes": _mlabel(p["month"]), "previsto": p["value"], "minimo_faixa": p["lo80"],
                                "maximo_faixa": p["hi80"]} for p in s["points"]],
                     "erro_backtest_pct": (s.get("backtest") or {}).get("mape")}
    return out


def _mlabel(ym: str) -> str:
    y, m = ym.split("-")
    return f"{metrics.MONTHS_PT[int(m) - 1]}/{y[2:]}"


def _classification(cls: dict) -> dict:
    if cls.get("status") != "ok":
        return {"status": cls.get("status"), "mensagem": cls.get("message")}
    by_class = {}
    for r in cls["rows"]:
        lst = by_class.setdefault(r["class"], [])
        if len(lst) < PER_CLASS:
            lst.append({"campanha": r["campaign"], "investimento": r["ad_spend"], "roas": r["roas"], "cpa": r["cpa"],
                        "motivo": r["factors"][0] if r["factors"] else None,
                        "confianca_pct": r["class_confidence"] * 100 if r.get("class_confidence") is not None else None})
    ml = cls.get("ml", {})
    return {"metodo": cls["method"], "regras": cls["rules"],
            "resumo": [{"classe": s["class"], "campanhas": s["count"], "investimento": s["ad_spend"], "roas": s["roas"]}
                       for s in cls["summary"]],
            "maiores_por_classe": by_class, "nao_classificadas": cls["not_classified"],
            "modelo_supervisionado": {"status": ml.get("status"), "treinado_com": ml.get("trained_on"),
                                      "acuracia": ml.get("accuracy"), "f1": ml.get("f1_macro"),
                                      "divergencias": ml.get("disagreements"),
                                      "importancia": [i["feature"] for i in ml.get("importance", [])[:3]]}}


def _budget(plan: dict) -> dict:
    """Plano de redistribuição: só as campanhas que mudam, com o ganho e a faixa de 80%."""
    if plan.get("status") != "ok":
        return {"status": plan.get("status"), "mensagem": plan.get("message")}
    return {"janela_dias": plan["days"], "objetivo": plan["basis"], "valor_movido": plan["moved"], "valor_ganho_estimado": plan["gain"],
            "valor_ganho_minimo": plan["gain_low"], "valor_ganho_maximo": plan["gain_high"], "ganho_estimado_pct": plan["gain_pct"],
            "campanhas": [{"campanha": r["campaign"], "investimento_atual": r["spend"], "investimento_sugerido": r["suggested"],
                           "variacao_pct": r["change_pct"], "valor_do_proximo_real": r["marginal_return"]}
                          for r in plan["rows"] if abs(r["change_pct"]) >= 2],
            "ressalva_clientes_novos": plan.get("new_customers_note"), "validacao": VALIDATION,
            "aviso": "A verba total não muda. Estimativa observacional; testar aos poucos."}


def _daily_forecast(fc: dict) -> dict:
    """Previsão diária de 30 dias: totais, faixa de 80%, confiabilidade e validação (sem a série dia a dia)."""
    if fc.get("status") != "ok":
        return {"status": fc.get("status"), "mensagem": fc.get("message")}
    alvos = {}
    for key, t in fc["targets"].items():
        if t.get("status") != "ok":
            alvos[key] = {"status": t.get("status"), "mensagem": t.get("message")}
            continue
        v = t["validation"]
        alvos[key] = {"rotulo": t["label"], "total_previsto": t["total"], "faixa_80": [t["low"], t["high"]],
                      "ultimos_30_dias_realizado": t["previous_period"], "variacao_pct": t["change_pct"],
                      "tendencia": t["trend"], "modelo": t["model_label"], "confiabilidade": t.get("reliability"),
                      "erro_total_backtest_pct": v["models"][t["model"]].get("total_error_pct"),
                      "mape_backtest_pct": v["models"][t["model"]].get("mape"),
                      "ganho_vs_referencia_pct": v.get("gain_vs_baseline_pct"),
                      "fatores": [f.get("text") if isinstance(f, dict) else f for f in (t.get("factors") or [])][:3]}
    d = fc.get("derived") or {}
    return {"horizonte_dias": fc["horizon"], "a_partir_de": fc.get("last_date"), "gerada_em": fc.get("generated_at"),
            "metricas": alvos,
            "derivados": {k: d.get(k) for k in ("roas", "media_result", "media_roi_pct", "cpa", "cac", "avg_ticket",
                                                "gross_profit", "after_media", "net_result") if d.get(k) is not None},
            "nota_lucro": d.get("profit_note"),
            "aviso": "Projeção estatística: risco, não prejuízo confirmado. Outros horizontes (7 a 90 dias) estão na página Previsões."}


def _finance(fin: dict) -> dict:
    cur = fin.get("current") or {}
    keys = ("revenue", "ad_spend", "conversions", "media_result", "media_roi_pct", "roas", "cpa", "cac", "avg_ticket",
            "gross_profit", "gross_margin_pct", "after_media", "breakeven_roas", "net_profit", "net_margin_pct")
    comp = fin.get("comparison")
    cov = cur.get("coverage") or {}
    partial = {"roas_com_custo": cov.get("gross_roas")} if 0 < (cov.get("gross_revenue_pct") or 0) < 99.5 else {}
    return {"periodo": cur.get("period"), "valores": {k: cur.get(k) for k in keys} | partial,
            "cobertura_pct": {k: v for k, v in cov.items() if k.endswith("_pct")},
            "periodo_anterior": comp and (comp.get("period") or comp.get("label")),
            "variacao_pct_vs_anterior": comp and {f"{k}_pct": v for k, v in comp["change_pct"].items() if v is not None},
            "notas": fin.get("notes", [])[:4],
            "legenda": "media_result=receita−investimento (NÃO é lucro); media_roi_pct=ROI de mídia em %; "
                       "after_media=quanto sobra depois dos produtos e da mídia (sem taxas, frete e impostos); breakeven_roas=ROAS que empata; "
                       "lucro/margem são null quando o arquivo não traz custos; after_media, breakeven_roas e net_profit também quando eles "
                       "cobrem pouca receita (cobertura_pct); cac é null sem a coluna de novos clientes"}


def _alerts(workspace_id: int) -> dict:
    alert_service.refresh(workspace_id)       # reavalia só se a última avaliação tiver mais de 15 minutos
    data = alert_service.listing(workspace_id, "open", None, 1, MAX_ALERTS)
    keys = ("kind", "title", "entity", "metric", "current_value", "reference_value", "reference_label",
            "impact", "impact_text", "priority_label", "confidence", "recommendation", "evidence")
    found = sorted(data.get("alerts", []), key=lambda a: (-_PRIO.get(a.get("priority"), 0), a.get("kind") == "opportunity"))
    periods = [a.get("period") for a in found]
    same = {"periodo": periods[0]} if periods and all(p == periods[0] for p in periods) else {}     # quase sempre é o mesmo: uma vez basta
    return {"total_abertos": data["total"],                       # a categoria não vai: o título já a diz
            "legenda": "kind: problem=já aconteceu nos dados; risk=projeção (não confirmado); opportunity=oportunidade", **same,
            "itens": [{k: a[k] for k in keys if a.get(k) is not None} | ({} if same else {"periodo": p}) for a, p in zip(found, periods)]}


_PRIO = {"low": 0, "medium": 1, "high": 2, "critical": 3}


def _goals(workspace_id: int) -> dict:
    st = goals_service.status(workspace_id)
    if not st.get("goals"):
        return {"cadastradas": 0, "observacao": "Nenhuma meta cadastrada."}
    return {"mes_avaliado": (st.get("period") or {}).get("label"), "fora_da_meta": st.get("breaches"),
            "itens": [{"meta": i.get("metric_label") or i.get("metric"), "escopo": i.get("scope"), "alvo": i.get("value"),
                       "realizado": i.get("actual"), "status": i.get("status"), "motivo": i.get("reason")}
                      for i in st.get("items", [])]}


def _safe(fn, *args):
    """Uma seção que falha não derruba o agente: vira uma observação."""
    try:
        return fn(*args)
    except Exception:
        return {"status": "indisponivel", "mensagem": "Não foi possível calcular esta seção agora."}


def build(workspace_id: int, spec: FilterSpec) -> dict:
    """Monta o contexto completo. Devolve {'context': dict, 'hash': str, 'empty': bool}."""
    with dashboard_service.shared_reads():
        return _build(workspace_id, spec)


def _build(workspace_id: int, spec: FilterSpec) -> dict:
    ov = dashboard_service.overview(workspace_id, spec)
    meta = ov["meta"]
    if ov.get("empty"):
        ctx = {"escopo": {"filtros": spec.to_dict(), "tem_dados_na_conta": meta["has_any_data"]},
               "observacao": "Não há dados para os filtros escolhidos." if meta["has_any_data"]
               else "Este workspace ainda não tem dados importados."}
        return {"context": sanitize(ctx), "hash": _hash(ctx), "empty": True}

    df, _ = add_campaign_key(load_context(workspace_id, spec)["frame"])
    # Sem período no filtro, as fichas também mostram os últimos 30 dias dos dados, o recorte do resumo financeiro.
    recent = None if spec.start or spec.end else df[df["date"] > df["date"].max() - pd.Timedelta(days=30)]
    cls = ml_service.classify(workspace_id, spec)
    ins = recommendation_service.insights(workspace_id, spec)
    clusters = ml_service.clusters(workspace_id, spec)
    anom = ml_service.anomalies(workspace_id, spec)
    # Por plataforma, a falha de uma campanha só se dilui no total (ex.: o pixel quebrado da demonstração).
    anom_campaign = ml_service.anomalies(workspace_id, spec, by="campaign") if df["campaign"].nunique() <= ml_service.MAX_ANOMALY_CAMPAIGNS else None
    fc = ml_service.forecast(workspace_id, spec)
    rk = ranking(df)
    platforms = _with_money(_seg(ov["by_platform"], "platform"), "platform", df, recent)
    campaigns = _campaigns(df, recent, cls)
    left = finance_service.after_media_by(df, [df["date"].dt.strftime("%Y-%m")])

    ctx = {
        "escopo": {"filtros": spec.to_dict(), "periodo": meta["period"], "moeda": meta["currency"],
                   "moeda_assumida": meta["currency_assumed"], "dados_de_demonstracao": meta["is_demo"],
                   "registros": ov["kpis"]["rows"], "observacoes": meta["notes"],
                   "aviso_atribuicao": meta.get("attribution_note"),
                   "definicao_de_campanha": rk.get("rule")},
        "kpis_do_periodo": {k: ov["kpis"][k] for k in ("ad_spend", "revenue", "roas", "acos", "cpa", "ctr", "cpc", "conversions",
                                                         "impressions", "clicks")},
        "nota_kpis": "ad_spend=investimento, revenue=receita, ctr e acos em % (acos=investimento÷receita), cpa e cpc na moeda do escopo",
        "comparacao_kpis": ov.get("comparison"),
        "mensal": [{"mes": m["month"], "rotulo": m["label"], "investimento": m["ad_spend"], "receita": m["revenue"],
                    "roas": m["roas"], "acos_pct": m["acos"], "cpa": m["cpa"], "ctr_pct": m["ctr"], "conversoes": m["conversions"],
                    "sobra": left.get(m["month"])} for m in ov["monthly"]],
        "por_plataforma": platforms,
        "campanhas": campaigns, "campanhas_total": int(df["campaign"].nunique()),
        "mensal_por_plataforma": _monthly_by(df, "platform", [p["platform"] for p in platforms]),
        "mensal_por_campanha": _monthly_by(df, "campaign", [c["campanha"] for c in campaigns]),
        "por_tipo_de_campanha": _seg(metrics.group(df, "campaign_type"), "campaign_type"),
        "por_pais": _seg(metrics.group(df, "country"), "country"),
        "por_setor": _seg(metrics.group(df, "industry"), "industry"),
        "variacao_mensal_do_roas": {
            "explicacao": "Para cada mês: ROAS vs. mês anterior e os segmentos que mais explicam a variação. "
                          "efeito_taxa = o segmento rendeu mais/menos; efeito_mix = a verba mudou de participação. "
                          "Os efeitos somam a variação total do ROAS.",
            "legenda": "s=segmento, roas=[anterior, atual], part=participação no investimento % [anterior, atual], "
                       "taxa=efeito taxa, mix=efeito mix (em pontos de ROAS)",
            "meses": _compact_drivers(ml_service.roas_drivers(workspace_id, spec).get("months", []))},
        "melhores_campanhas": rk.get("best"), "piores_campanhas": rk.get("worst"),
        "criterio_ranking": f"campanhas com investimento a partir de {rk.get('min_spend')} (mediana do recorte); melhores só com ROAS acima da média, piores só abaixo",
        "previsao_3_meses": _forecast(fc),
        "classificacao_campanhas": _classification(cls),
        "agrupamentos_kmeans": ({"grupos": [{k: g[k] for k in ("id", "name", "size", "spend_share", "roas", "cpa", "ctr", "traits")}
                                            for g in clusters["groups"]], "silhouette": clusters["silhouette_best"],
                                 "qualidade": clusters["quality"]} if clusters.get("status") == "ok"
                                else {"status": clusters.get("status"), "mensagem": clusters.get("message")}),
        "anomalias": _anomalies(anom, anom_campaign),
        "recomendacoes": [{k: r[k] for k in ("title", "problem", "reason", "action", "caveat")} | {
            "indicador": r["indicator"], "impacto_estimado": r["impact"]} for r in ins.get("recommendations", [])],
        "plano_de_verba": _budget(ins.get("budget_plan") or {}),
        "campanhas_perdendo_forca": [{"campanha": i["scope"], "metrica": i["metric_label"], "variacao_pct": i["change_pct"],
                                      "descricao": describe(i), "causa_provavel": i["cause"], "acao": i["action"]}
                                     for i in by_scope(ins.get("fatigue", []))[:6]],
        "rentabilidade_30_dias": _safe(lambda: _finance(finance_service.summary(workspace_id, spec))),
        "previsao_diaria_30_dias": _safe(lambda: _daily_forecast(ml_service.forecast_daily(workspace_id, spec, 30))),
        "alertas_abertos_do_workspace": _safe(_alerts, workspace_id),
        "metas_do_workspace": _safe(_goals, workspace_id),
    }
    clean = sanitize(ctx)
    return {"context": clean, "hash": _hash(clean), "empty": False}


def _compact_drivers(months: list[dict]) -> list[dict]:
    r = lambda v, d=2: None if v is None else round(v, d)
    return [{"mes": m["label"], "vs": m["vs"], "roas": [r(m["roas_prev"]), r(m["roas_cur"])], "variacao": r(m["roas_change"], 3),
             "responsaveis": {dim: [{"s": x["segment"], "roas": [r(x["roas_prev"]), r(x["roas_cur"])],
                                      "part": [r(x["share_prev_pct"], 1), r(x["share_cur_pct"], 1)],
                                      "taxa": r(x["rate_effect"], 3), "mix": r(x["mix_effect"], 3)} for x in lst]
                              for dim, lst in m["drivers"].items()}} for m in months]


def _hash(ctx: dict) -> str:
    return hashlib.sha256(json.dumps(ctx, sort_keys=True, default=str).encode()).hexdigest()[:32]


# Quando o provedor gratuito tem limite de tamanho, primeiro as seções mais longas são encurtadas; só depois saem inteiras.
SHORT_LIST = 10                                                  # campanhas e anomalias que ficam nas listas encurtadas
SHORT_CAMPAIGN = ("campanha", "investimento", "receita", "roas", "sobra", "receita_com_custo_pct", "classe", "ultimos_30_dias")


def _fewer_digits(value):
    """Dinheiro sem centavos a partir de 1.000 e duas casas no resto: o que a resposta escreve."""
    if isinstance(value, float):
        value = round(value) if abs(value) >= 1000 else round(value, 2)
        return int(value) if value == int(value) else value
    if isinstance(value, dict):
        return {k: _fewer_digits(v) for k, v in value.items()}
    return [_fewer_digits(v) for v in value] if isinstance(value, list) else value


def _short_row(row: dict, keys) -> dict:
    last = row.get("ultimos_30_dias")
    return {k: v for k, v in row.items() if k in keys} | (
        {"ultimos_30_dias": {k: last[k] for k in ("investimento", "roas", "sobra")}} if last else {})


def _short_anomalies(a: dict) -> dict:
    if "negativas_por_campanha" not in a:
        return a
    return {**a, "negativas_por_campanha": [{k: v for k, v in x.items() if k not in ("inicio", "fim")}
                                            for x in a["negativas_por_campanha"][:SHORT_LIST]]}


def _main_segment(v: dict) -> dict:
    return {**v, "meses": [{**m, "responsaveis": {dim: top[:1] for dim, top in m["responsaveis"].items()}} for m in v["meses"]]}


def _short_classes(c: dict) -> dict:
    return {**c, "maiores_por_classe": {name: rows[:3] for name, rows in c["maiores_por_classe"].items()}}


# Nesta ordem, do menos para o mais essencial. (seção, o que sai, como encurtar) ou o nome da seção que sai inteira.
# As séries por mês de cada campanha e plataforma saem antes de perder qualquer resposta de causa, previsão ou recomendação.
REDUCE = (
    ("por_plataforma", "detalhes dos últimos 30 dias", lambda rows: [_short_row(r, r) for r in rows]),
    ("campanhas", "detalhes", lambda rows: [_short_row(r, SHORT_CAMPAIGN) for r in rows]),
    ("anomalias", "as mais antigas", _short_anomalies),
    ("mensal_por_campanha", "as menores", lambda m: {**m, "series": m["series"][:5]}),
    ("campanhas", "as menores", lambda rows: rows[:SHORT_LIST]),
    "mensal_por_campanha", "mensal_por_plataforma",
    ("variacao_mensal_do_roas", "segundo segmento", _main_segment),
    ("variacao_mensal_do_roas", "meses antigos", lambda v: {**v, "meses": v["meses"][-3:]}),
    "agrupamentos_kmeans", "por_setor", "por_tipo_de_campanha", "por_pais", "variacao_mensal_do_roas", "anomalias", "previsao_3_meses",
    "mensal", "campanhas", ("classificacao_campanhas", "as menores", _short_classes),
    "campanhas_perdendo_forca", "classificacao_campanhas", "plano_de_verba", "recomendacoes")


def fit(ctx: dict, max_chars: int | None) -> dict:
    """Reduz o contexto até caber no limite: encurta, tira seções na ordem acima e registra o que saiu.
    Seções essenciais (escopo, KPIs, rentabilidade, previsão diária, alertas, metas) nunca são removidas."""
    if not max_chars or len(to_json(ctx)) <= max_chars:
        return ctx
    out, removed, notes = _fewer_digits(ctx), [], []

    def result(extra=()):
        kept = {k: v for k, v in out.items() if k not in removed or k in extra}
        gone = [k for k in removed if k not in extra] + [n for n in notes if n.split(" (")[0] in kept]
        return {**kept, "secoes_omitidas_por_limite": gone} if gone else kept
    fits = lambda extra=(): len(to_json(result(extra))) <= max_chars

    for step in REDUCE:
        if fits():
            break
        if isinstance(step, str):
            removed += [step] if step in out else []
            continue
        key, what, short = step
        if out.get(key) and "status" not in out[key]:
            less = short(out[key])
            notes += [f"{key} ({what})"] if less != out[key] else []
            out[key] = less
    al = out.get("alertas_abertos_do_workspace")
    if not fits() and isinstance(al, dict) and al.get("itens"):   # por fim, só os 5 alertas mais prioritários
        out["alertas_abertos_do_workspace"] = {**al, "itens": [{k: v for k, v in a.items() if k not in ("evidence", "impact_text")}
                                                                for a in al["itens"][:5]]}
        notes.append("alertas_abertos_do_workspace (detalhes)")
    fc = out.get("previsao_diaria_30_dias")
    if not fits() and isinstance(fc, dict) and isinstance(fc.get("metricas"), dict):
        out["previsao_diaria_30_dias"] = {**fc, "metricas": {k: {kk: vv for kk, vv in m.items() if kk != "fatores"}
                                                              for k, m in fc["metricas"].items()}}
        notes.append("previsao_diaria_30_dias (fatores)")
    back = []
    for key in reversed(removed):                       # a última a sair pode ser grande: volta o que ainda couber no espaço livre
        if fits((*back, key)):
            back.append(key)
    return result(back)


def to_json(ctx: dict) -> str:
    return json.dumps(ctx, ensure_ascii=False, separators=(",", ":"), default=str)
