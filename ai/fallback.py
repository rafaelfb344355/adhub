"""Modo de reserva: respostas por regras, sem LLM, a partir do mesmo contexto.

Usado quando o Azure OpenAI não está configurado ou falha. Reconhece as
perguntas mais comuns por palavras-chave e responde só com números do
contexto. Não entende perguntas livres como um LLM; quando não reconhece a
pergunta, mostra o resumo e o que é possível perguntar.
"""
from __future__ import annotations

import re
import unicodedata

from machine_learning.common import pt
from services import metrics

MONTHS = {"janeiro": 1, "jan": 1, "fevereiro": 2, "fev": 2, "marco": 3, "mar": 3, "abril": 4, "abr": 4, "maio": 5, "mai": 5,
          "junho": 6, "jun": 6, "julho": 7, "jul": 7, "agosto": 8, "ago": 8, "setembro": 9, "set": 9, "outubro": 10, "out": 10,
          "novembro": 11, "nov": 11, "dezembro": 12, "dez": 12}
DIM_LABEL = {"platform": "plataforma", "campaign_type": "tipo de campanha", "country": "país", "industry": "setor"}
SYMBOLS = metrics.SYMBOLS
SUGGESTIONS = ["Por que o ROAS caiu em dezembro?", "Qual plataforma apresenta o melhor retorno?", "Onde devo investir mais verba?",
               "Quais campanhas estão consumindo orçamento sem gerar retorno?", "Quais campanhas devo escalar?",
               "Como devo dividir a verba entre as campanhas?", "Quais campanhas estão perdendo força?",
               "Qual a previsão de receita para os próximos três meses?", "Quais países apresentam maior potencial de crescimento?",
               "Qual foi meu lucro nos últimos 30 dias?", "Quanto devo faturar nos próximos 30 dias?",
               "Quais alertas estão abertos?", "Estou dentro das metas?"]


def _norm(t: str) -> str:
    return unicodedata.normalize("NFKD", t.lower()).encode("ascii", "ignore").decode()


class Fmt:
    def __init__(self, ctx):
        self.cur = SYMBOLS.get(ctx["escopo"].get("moeda"), ctx["escopo"].get("moeda", "US$"))

    def money(self, v, d=0):
        return "—" if v is None else f"{self.cur} {pt(v, d)}"

    def big(self, v):
        if v is None:
            return "—"
        return f"{self.cur} {pt(v / 1e6, 1)} mi" if abs(v) >= 1e6 else self.money(v)

    @staticmethod
    def roas(v):
        return "—" if v is None else f"{pt(v, 2)}x"

    @staticmethod
    def pct(v, d=1):
        return "—" if v is None else f"{pt(v, d)}%"


def _page(text: str) -> str:
    """Indicação de uma página que some do menu na versão enxuta (CORE_MODE)."""
    from flask import current_app, has_app_context
    return "" if has_app_context() and current_app.config.get("CORE_MODE") else text


def _caveats(ctx) -> list[str]:
    out = []
    if ctx["escopo"].get("dados_de_demonstracao"):
        out.append("Estes são dados sintéticos de demonstração.")
    if ctx["escopo"].get("moeda_assumida"):
        out.append(f"A moeda não foi informada no arquivo; os valores foram tratados como {ctx['escopo'].get('moeda')}.")
    return out


def _find_month(q: str, ctx) -> dict | None:
    months = ctx["variacao_mensal_do_roas"]["meses"]
    for word in re.findall(r"[a-z]+", q):
        if word in MONTHS:
            for m in reversed(months):
                if MONTHS[m["mes"].split("/")[0]] == MONTHS[word]:
                    return m
    return None


def why_roas(ctx, q, f: Fmt) -> str:
    m = _find_month(q, ctx)
    months = ctx["variacao_mensal_do_roas"]["meses"]
    if m is None:
        if not months:
            return "Não há meses suficientes no recorte para comparar a variação do ROAS."
        m = min(months, key=lambda x: x["variacao"] if x["variacao"] is not None else 0)
        intro = f"O mês com a maior queda de ROAS no recorte foi **{m['mes']}**."
    else:
        intro = ""
    prev, cur = m["roas"]
    direction = "caiu" if (m["variacao"] or 0) < 0 else "subiu"
    lines = [f"{intro} Em **{m['mes']}** o ROAS {direction} de {f.roas(prev)} para {f.roas(cur)} "
             f"({pt(m['variacao'], 2)} ponto) em relação a {m['vs']}.".strip(), "", "### O que mais explica a variação"]
    for dim, items in m["responsaveis"].items():
        if not items:
            continue
        x = items[0]
        main = "taxa" if abs(x["taxa"] or 0) >= abs(x["mix"] or 0) else "mix"
        why = (f"o ROAS desse segmento foi de {f.roas(x['roas'][0])} para {f.roas(x['roas'][1])}" if main == "taxa"
               else f"a participação no investimento foi de {pt(x['part'][0], 1)}% para {pt(x['part'][1], 1)}%")
        lines.append(f"- **Por {DIM_LABEL.get(dim, dim)}: {x['s']}**: {why} "
                     f"(efeito {'taxa' if main == 'taxa' else 'mix'} de {pt(x[main], 3)} ponto).")
    lines += ["", "Efeito taxa: o segmento rendeu mais ou menos. Efeito mix: a verba mudou de lugar entre segmentos. "
              "As dimensões são vistas separadamente; não somam entre si."]
    return "\n".join(lines)


def best_platform(ctx, q, f: Fmt) -> str:
    rows = sorted([r for r in ctx["por_plataforma"] if r["roas"] is not None], key=lambda r: -r["roas"])
    if not rows:
        return "Não há dados de receita e investimento por plataforma neste recorte."
    b = rows[0]
    if len(rows) == 1:
        return (f"O filtro atual inclui só **{b['platform']}** (ROAS de {f.roas(b['roas'])}, CPA de {f.money(b['cpa'], 2)}). "
                "Para comparar plataformas, remova o filtro de plataforma no topo da tela.")
    lines = [f"**{b['platform']}** tem o melhor retorno: ROAS de {f.roas(b['roas'])}, com "
             f"{f.pct(b['participacao_invest_pct'])} do investimento.", "", "### Por plataforma"]
    lines += [f"- **{r['platform']}**: ROAS {f.roas(r['roas'])}, CPA {f.money(r['cpa'], 2)}, "
              f"{f.pct(r['participacao_invest_pct'])} do investimento" for r in rows]
    lines += ["", "Cada plataforma atribui conversões pelo próprio modelo; parte da diferença pode ser atribuição."]
    return "\n".join(lines)


def _class_list(ctx, name, f: Fmt, n=5) -> list[str]:
    def why(c):
        m = c.get("motivo") or ""
        return "" if m.startswith("ROAS de") else f" {m}."
    return [f"- **{c['campanha']}**: ROAS {f.roas(c['roas'])}, {f.money(c['investimento'])} investidos.{why(c)}"
            for c in ctx["classificacao_campanhas"].get("maiores_por_classe", {}).get(name, [])[:n]]


def invest_more(ctx, q, f: Fmt) -> str:
    cls = ctx["classificacao_campanhas"]
    if "resumo" not in cls:
        return cls.get("mensagem") or "Não há campanhas suficientes para classificar neste recorte."
    s = {x["classe"]: x for x in cls["resumo"]}
    esc = s.get("Escalar", {})
    lines = [f"As **{esc.get('campanhas', 0)} campanhas classificadas como Escalar** são o melhor destino para mais verba: "
             f"ROAS de {f.roas(esc.get('roas'))} com {f.big(esc.get('investimento'))} investidos hoje.", "",
             "### Maiores campanhas para escalar"] + _class_list(ctx, "Escalar", f)
    recs = [r for r in ctx["recomendacoes"] if "verba" in r["title"].lower()]
    if recs:
        lines += ["", "### Recomendações dos modelos"] + [f"- **{r['title']}**: {r['action']}" for r in recs[:2]]
    lines += ["", "Aumente a verba aos poucos e acompanhe o ROAS: o retorno costuma cair conforme o investimento cresce."]
    return "\n".join(lines)


def pause(ctx, q, f: Fmt) -> str:
    cls = ctx["classificacao_campanhas"]
    if "resumo" not in cls:
        return cls.get("mensagem") or "Não há campanhas suficientes para classificar neste recorte."
    s = {x["classe"]: x for x in cls["resumo"]}
    p = s.get("Pausar", {})
    lines = [f"**{p.get('campanhas', 0)} campanhas** estão classificadas como Pausar: consomem {f.big(p.get('investimento'))} "
             f"com ROAS de {f.roas(p.get('roas'))}.", "", "### Maiores em investimento"] + _class_list(ctx, "Pausar", f)
    worst = ctx.get("piores_campanhas") or []
    if worst:
        lines += ["", "### Menores ROAS entre campanhas relevantes"] + [
            f"- **{w['campaign']}**: ROAS {f.roas(w['roas'])}, {f.money(w['ad_spend'])} investidos" for w in worst[:3]]
    lines += ["", "Antes de pausar, confira sua margem: ROAS acima de 1x pode dar lucro dependendo do produto."]
    return "\n".join(lines)


def budget(ctx, q, f: Fmt) -> str:
    p = ctx.get("plano_de_verba") or {}
    if "campanhas" not in p:
        return p.get("mensagem") or "Não há histórico suficiente para recomendar uma divisão da verba."
    lines = [f"Mantendo o mesmo total, mova **{f.money(p['valor_movido'])}** entre as campanhas. Ganho estimado em {p['janela_dias']} dias: "
             f"**{f.money(p['valor_ganho_estimado'])}** de {p['objetivo']} (faixa de 80%: {f.money(p['valor_ganho_minimo'])} a "
             f"{f.money(p['valor_ganho_maximo'])}).", "", "### Mudanças"]
    lines += [f"- **{c['campanha']}**: {f.money(c['investimento_atual'])} → {f.money(c['investimento_sugerido'])} "
              f"({'+' if c['variacao_pct'] > 0 else ''}{pt(c['variacao_pct'], 0)}%)" for c in p["campanhas"]]
    lines += ["", "É uma estimativa a partir do histórico, não de um experimento. Mude aos poucos e reavalie em duas semanas."]
    return "\n".join(lines)


def worn_out(ctx, q, f: Fmt) -> str:
    items = ctx.get("campanhas_perdendo_forca") or []
    if not items:
        return "Nenhuma campanha mostra piora gradual nas últimas semanas."
    lines = ["Campanhas com piora gradual, já descontada a sazonalidade:", ""]
    lines += [f"- **{i['campanha']}**: {i['descricao']} Causa provável: {i['causa_provavel']}. {i['acao']}" for i in items]
    return "\n".join(lines)


def scale(ctx, q, f: Fmt) -> str:
    return invest_more(ctx, q, f)


def forecast(ctx, q, f: Fmt) -> str:
    fc = ctx["previsao_3_meses"]
    if "receita" not in fc:
        return fc.get("mensagem") or "Não há histórico suficiente para prever."
    r = fc["receita"]
    total = r.get("total_previsto_no_periodo") or sum(m["previsto"] for m in r["meses"])
    lines = [f"A receita prevista para os próximos 3 meses soma **{f.big(total)}**.", "",
             f"### Mês a mês (faixa de {r.get('faixa_de_confianca_pct', 80)}% de confiança)"]
    lines += [f"- **{m['mes']}**: {f.money(m['previsto'])} (entre {f.money(m['minimo_faixa'])} e {f.money(m['maximo_faixa'])})"
              for m in r["meses"]]
    if fc.get("explicacao"):
        lines += ["", fc["explicacao"][0]]
    lines += [n for n in (fc.get("observacoes") or [])]
    return "\n".join(lines)


def countries(ctx, q, f: Fmt) -> str:
    rows = [r for r in ctx["por_pais"] if r["roas"] is not None]
    if not rows:
        return "Não há dados por país neste recorte."
    avg = ctx["kpis_do_periodo"]["roas"]
    potential = sorted([r for r in rows if r["roas"] >= avg], key=lambda r: (r["participacao_invest_pct"] or 0))
    lines = [f"Países com ROAS acima da média do recorte ({f.roas(avg)}) e participação pequena no investimento têm mais espaço "
             "para crescer.", "", "### Maior potencial"]
    lines += [f"- **{r['country']}**: ROAS {f.roas(r['roas'])} com só {f.pct(r['participacao_invest_pct'])} do investimento"
              for r in potential[:3]] or ["- Nenhum país está acima da média do recorte."]
    below = sorted([r for r in rows if r["roas"] < avg], key=lambda r: r["roas"])[:2]
    if below:
        lines += ["", "### Abaixo da média"] + [f"- **{r['country']}**: ROAS {f.roas(r['roas'])}" for r in below]
    lines += ["", "Potencial aqui é uma leitura do histórico; confirme com testes de verba graduais."]
    return "\n".join(lines)


def anomalies(ctx, q, f: Fmt) -> str:
    a = ctx["anomalias"]
    items = [x for x in a.get("principais", []) if x["is_negative"]]
    if not items:
        return a.get("mensagem") or "Nenhuma anomalia negativa detectada neste recorte."
    lines = [f"Foram detectados {a.get('total')} alertas ({a.get('granularidade')}). Os negativos mais recentes:", ""]
    lines += [f"- **{x['metric_label']} em {x['kind']} · {x['scope']}** na {x['periodo']}: variação de {pt(x['change_pct'], 0)}% "
              "em relação ao esperado." for x in items[:5]]
    return "\n".join(lines)


def _sec(ctx, key):
    v = ctx.get(key)
    return v if isinstance(v, dict) and v.get("status") not in ("indisponivel",) else None


def profit(ctx, q, f: Fmt) -> str:
    fin = _sec(ctx, "rentabilidade_30_dias")
    if not fin:
        return "Não consegui calcular a rentabilidade agora. Veja a página Rentabilidade."
    v, per = fin["valores"], fin.get("periodo") or {}
    when = f"de {per.get('start')} a {per.get('end')}" if per.get("start") else "no período"
    lines = []
    if v.get("net_profit") is not None:
        lines.append(f"O lucro líquido {when} foi de **{f.money(v['net_profit'])}** (margem de {f.pct(v.get('net_margin_pct'))}).")
        if v.get("gross_profit") is not None:
            lines.append(f"Lucro bruto: {f.money(v['gross_profit'])} (margem bruta de {f.pct(v.get('gross_margin_pct'))}).")
    else:
        lines.append("Não dá para calcular lucro: o arquivo importado não traz custo dos produtos nem outros custos.")
        if v.get("media_result") is not None:
            lines.append(f"O **resultado sobre a mídia** (receita − investimento) {when} foi de **{f.money(v['media_result'])}**, "
                         f"com ROI de mídia de {f.pct(v.get('media_roi_pct'))}. Isso não é lucro.")
    lines.append(f"Receita {f.money(v.get('revenue'))}, investimento {f.money(v.get('ad_spend'))}, ROAS {f.roas(v.get('roas'))}, "
                 f"CPA {f.money(v.get('cpa'), 2)}, ticket médio {f.money(v.get('avg_ticket'), 2)}.")
    if "cac" in q:
        cac = (f"O CAC {when} foi de **{f.money(v['cac'], 2)}**." if v.get("cac") is not None else
               "CAC indisponível: o arquivo não traz a coluna de novos clientes.")
        if "lucro" not in q and "margem" not in q:
            return cac + f" Para comparação, o CPA foi de {f.money(v.get('cpa'), 2)}."
        lines.append(cac)
    ch = fin.get("variacao_pct_vs_anterior") or {}
    if ch.get("revenue_pct") is not None:
        lines.append(f"Em relação aos 30 dias anteriores: receita {pt(ch['revenue_pct'], 1)}%"
                     + (f", investimento {pt(ch['ad_spend_pct'], 1)}%." if ch.get("ad_spend_pct") is not None else "."))
    lines += ["", "Para incluir lucro e margem, importe colunas de custo dos produtos e outros custos."] if v.get("net_profit") is None else []
    return "\n".join(lines)


def daily_forecast(ctx, q, f: Fmt) -> str:
    fc = _sec(ctx, "previsao_diaria_30_dias")
    if not fc or "metricas" not in fc:
        return (fc or {}).get("mensagem") or "Não há histórico suficiente para a previsão diária."
    lines = [f"### Próximos {fc['horizonte_dias']} dias (a partir de {fc.get('a_partir_de')})"]
    for key in ("revenue", "ad_spend", "conversions", "new_customers"):
        m = fc["metricas"].get(key)
        if not m or "total_previsto" not in m:
            continue
        money = key in ("revenue", "ad_spend")
        fmt = (lambda x: f.money(x)) if money else (lambda x: pt(x, 0))
        lines.append(f"- **{m['rotulo']}**: {fmt(m['total_previsto'])} (faixa de 80%: {fmt(m['faixa_80'][0])} a {fmt(m['faixa_80'][1])}); "
                     f"{pt(m['variacao_pct'] or 0, 1)}% vs. últimos 30 dias; confiabilidade {m.get('confiabilidade')}.")
    d = fc.get("derivados") or {}
    if d.get("roas") is not None:
        lines.append(f"- ROAS previsto {f.roas(d['roas'])}" + (f", CPA {f.money(d['cpa'], 2)}" if d.get("cpa") else "") + ".")
    if fc.get("nota_lucro"):
        lines += ["", fc["nota_lucro"]]
    lines += ["", "É uma projeção estatística (risco, não resultado confirmado)." + _page(" Outros horizontes estão na página Previsões.")]
    return "\n".join(lines)


def open_alerts(ctx, q, f: Fmt) -> str:
    al = _sec(ctx, "alertas_abertos_do_workspace")
    if not al or not al.get("itens"):
        return "Não há alertas abertos neste workspace agora."
    want = "opportunity" if re.search(r"oportunidad", q) else None
    items = [a for a in al["itens"] if (a["kind"] == want if want else a["kind"] != "opportunity")] or al["itens"]
    kind = {"problem": "Problema", "risk": "Risco (projeção)", "opportunity": "Oportunidade"}
    lines = [f"Há {al['total_abertos']} alerta(s) aberto(s). Os principais:", ""]
    for a in items[:5]:
        lines.append(f"- **{kind.get(a['kind'], a['kind'])} · {a['title']}** ({a['priority_label']}): {a.get('evidence') or ''} "
                     f"Recomendação: {a.get('recommendation') or '—'}")
    lines += ["", "Riscos são projeções, não prejuízo confirmado. Detalhes e histórico na página Alertas."]
    return "\n".join(lines)


def goals(ctx, q, f: Fmt) -> str:
    gs = _sec(ctx, "metas_do_workspace")
    if not gs or not gs.get("itens"):
        return (gs or {}).get("observacao") or "Nenhuma meta cadastrada." + _page(" Cadastre na página Metas.")
    lines = [f"Metas avaliadas em {gs.get('mes_avaliado')}: {gs.get('fora_da_meta')} fora da meta.", ""]
    label = {"ok": "dentro", "breach": "FORA", "no_data": "sem dados"}
    for i in gs["itens"]:
        real = "—" if i.get("realizado") is None else pt(i["realizado"], 2)
        lines.append(f"- **{i['meta']}** ({i['escopo']}): alvo {pt(i['alvo'], 2)}, realizado {real} → {label.get(i['status'], i['status'])}"
                     + (f". {i['motivo']}" if i.get("motivo") else ""))
    return "\n".join(lines)


def summary(ctx, q, f: Fmt) -> str:
    k = ctx["kpis_do_periodo"]
    lines = [f"No recorte, o investimento foi de {f.big(k['ad_spend'])} e a receita de {f.big(k['revenue'])}, "
             f"com ROAS de {f.roas(k['roas'])}, CPA de {f.money(k['cpa'], 2)} e CTR de {f.pct(k['ctr'], 2)}."]
    if ctx["recomendacoes"]:
        r = ctx["recomendacoes"][0]
        lines += ["", "### Principal recomendação", f"**{r['title']}**: {r['action']}"]
    lines += ["", "Neste modo eu respondo perguntas como:"] + [f"- {s}" for s in SUGGESTIONS[:5]]
    return "\n".join(lines)


INTENTS = [
    (r"lucro|margem|rentabil|prejuizo|\bcac\b|ticket medio|\broi\b|resultado sobre", profit),
    (r"(proxim[oa]s?|nos) (7|15|30|trinta) dias|faturar|vou vender|previsao (diaria|de 30)", daily_forecast),
    (r"alertas? (abert|ativ)|quais alertas|oportunidades? (abert|ativ|detect)|riscos?", open_alerts),
    (r"\bmetas?\b|objetivo", goals),
    (r"(por ?que|motivo|causa|explica).*(roas|retorno|receita|caiu|subiu|queda)|(caiu|queda|subiu).*(roas|receita)", why_roas),
    (r"previs|proxim[oa]s? (3|tres|meses)|projec|futuro", forecast),
    (r"pais|paises|potencial de crescimento|mercado", countries),
    (r"anomal|alerta|fora do normal|estranh", anomalies),
    (r"perdendo forca|desgast|cansad|fadiga|satura", worn_out),
    (r"(redistribui|dividir|realoca|mover|plano).*(verba|orcamento)|(verba|orcamento).*(redistribui|dividir|realoca)", budget),
    (r"sem (gerar )?retorno|desperdi|consumindo|pausar|parar|cortar|piores", pause),
    (r"escalar|investir mais|mais verba|onde (devo )?investir|aumentar (a )?verba", invest_more),
    (r"(qual|melhor).*(plataforma|canal)|plataforma.*(melhor|retorno)", best_platform),
]


def answer(ctx: dict, question: str) -> str:
    if "kpis_do_periodo" not in ctx:
        return ctx.get("observacao") or "Não há dados para responder."
    q = _norm(question)
    f = Fmt(ctx)
    for pattern, fn in INTENTS:
        if re.search(pattern, q):
            text = fn(ctx, q, f)
            break
    else:
        text = summary(ctx, q, f)
    notes = _caveats(ctx)
    return text + ("\n\n" + " ".join(notes) if notes else "")
