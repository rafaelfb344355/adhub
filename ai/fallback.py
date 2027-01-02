"""Modo de reserva: respostas por regras, sem LLM, a partir do mesmo contexto.

Usado quando o Azure OpenAI não está configurado ou falha. Reconhece as
perguntas mais comuns por palavras-chave, mais as plataformas, campanhas e
meses citados, e responde só com números do contexto. Não entende perguntas
livres como um LLM; quando não reconhece a pergunta, diz isso e mostra o que é
possível perguntar.
"""
from __future__ import annotations

import re
import unicodedata

from machine_learning.common import plural, pt
from services import metrics
from services.finance_service import MIN_COST_COVERAGE
from services.platforms import BUILTIN

MONTHS = {"janeiro": 1, "jan": 1, "fevereiro": 2, "fev": 2, "marco": 3, "mar": 3, "abril": 4, "abr": 4, "maio": 5, "mai": 5,
          "junho": 6, "jun": 6, "julho": 7, "jul": 7, "agosto": 8, "ago": 8, "setembro": 9, "set": 9, "outubro": 10, "out": 10,
          "novembro": 11, "nov": 11, "dezembro": 12, "dez": 12}
DIM_LABEL = {"platform": "plataforma", "campaign_type": "tipo de campanha", "country": "país", "industry": "setor"}
SYMBOLS = metrics.SYMBOLS
SUGGESTIONS = ["Por que o ROAS caiu em dezembro?", "Qual plataforma apresenta o melhor retorno?", "Onde devo investir mais verba?",
               "Quais campanhas estão consumindo orçamento sem gerar retorno?", "Quais campanhas devo escalar?",
               "Como devo dividir a verba entre as campanhas?", "Quais campanhas estão perdendo força?",
               "Qual a previsão de receita para os próximos três meses?", "Qual a pior campanha?", "Qual meu ACoS?",
               "Qual foi meu lucro nos últimos 30 dias?", "Quanto devo faturar nos próximos 30 dias?",
               "Quais alertas estão abertos?", "Estou dentro das metas?"]
UNKNOWN = "Não consegui responder essa pergunta no modo de regras. Veja o que sei responder:"
UNKNOWN_PERIOD = ("No modo de regras respondo pelo período dos filtros, por mês ou pelos últimos 30 dias dos dados. Para outro período, escolha "
                  "as datas no filtro do topo da tela e pergunte sem citar a data. Veja o que sei responder:")
METRICS = [  # (palavras na pergunta, chave no contexto, chave nos KPIs, nome com artigo, formato, maior é melhor)
    (r"\bt?acos\b", "acos_pct", "acos", "o ACoS", "pct", False),
    (r"\bcpa\b|custo por (conversao|venda|pedido|aquisicao)", "cpa", "cpa", "o CPA", "cents", False),
    (r"\bctr\b|taxa de cliques?", "ctr_pct", "ctr", "o CTR", "pct2", True),
    (r"\broas\b|retorno", "roas", "roas", "o ROAS", "roas", True),
    (r"lucr|margem|sobr(a|ou)\b|prejuizo|perd\w+ dinheiro", "sobra", None, "a sobra depois dos produtos e dos anúncios", "left", True),
    (r"receita|fatur|vend(as|e|em|endo|i|emos|eu|eram)\b", "receita", "revenue", "a receita", "money", True),
    (r"\binvisto\b|\binvest(i|iu|imos|iram|ido|imentos?)\b|\bgast(o|a|am|ando|ei|amos|ou|aram)\b|verba", "investimento", "ad_spend", "o investimento", "money", True),
    (r"convers(ao|oes)|converte|pedidos", "conversoes", "conversions", "o número de conversões", "count", True),
]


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

    def left(self, v):
        return "—" if v is None else f"{'-' if v < 0 else ''}{self.money(abs(v))}"

    def show(self, v, kind):
        return {"pct": self.pct, "pct2": lambda x: self.pct(x, 2), "roas": self.roas, "money": self.money, "left": self.left,
                "cents": lambda x: self.money(x, 2), "count": lambda x: "—" if x is None else pt(x, 0)}[kind](v)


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


def _dates(period: dict | None) -> str:
    """{'start': '2025-12-02', 'end': '2025-12-31'} -> 'de 02/12 a 31/12/2025'."""
    if not (period or {}).get("start"):
        return "no período"
    (y0, m0, d0), (y1, m1, d1) = period["start"].split("-"), period["end"].split("-")
    return f"de {d0}/{m0}{'' if y0 == y1 else '/' + y0} a {d1}/{m1}/{y1}"


def _metric(q: str):
    return next((m for m in METRICS if re.search(m[0], q)), None)


DEGREE = r"mais|menos|maior(?:es)?|menor(?:es)?"
NO_RETURN = r"\bnao (?:\w+ ){0,3}(?:lucr|retorno|resultado|vend|convert|compens|se pag)"          # "não dá lucro", "não está vendendo"


def _descending(q: str, higher: bool) -> bool:
    """Ordem pedida: "vendeu mais" do maior para o menor; "melhor CPA", do menor para o maior."""
    less = re.search(r"\bmeno(s|r|res)\b", q)
    if re.search(rf"prejuizo|\bperd|{NO_RETURN}", q):
        return bool(less)
    if re.search(rf"\b({DEGREE})\b", q):
        return not less
    return higher != bool(re.search(r"\bpior", q))


def _superlative(name: str, desc: bool) -> str:
    return f"{name[:2]}{'maior' if desc else 'menor'} {name[2:]}"                # "a receita" -> "a maior receita"


# ---- período citado que as regras não sabem recortar

OTHER_PERIOD = (r"\b(ontem|anteontem|semanas?|quinzena|bimestres?|trimestres?|semestres?)\b|\bdia \d{1,2}\b|\b\d{1,2}/\d{1,4}\b"
                rf"|\b(?:{'|'.join(MONTHS)})(?: de)?(?: 20\d\d)? (?:a|ate) (?:{'|'.join(MONTHS)})\b"                # "de janeiro a março"
                r"|\bultimos (?!30\b|trinta\b)\w+ (dias|meses)\b|\b(?!30\b)\d+ dias\b|\bquant[oa]s?\b.*\bhoje\b|\bhoje\b.*\bquant[oa]s?\b")


# Só quando não é o nome de uma campanha.
EVENT = r"\bblack ?friday\b|\bcyber ?monday\b|\bnatal\b|\bcarnaval\b|\bpascoa\b|\bano novo\b|\bdia d[aoe]s? [a-z]{3,}"


def _other_period(q: str, ctx) -> bool:
    """Dia, semana, trimestre, data comemorativa ou um ano que não é o do recorte: responder com o total do período seria responder outra coisa."""
    if re.search(OTHER_PERIOD, q) or re.search(EVENT, q) and not _campaign(q, ctx, set()):
        return True
    period, years = ctx["escopo"].get("periodo") or {}, set(re.findall(r"\b20\d\d\b", q))
    if _months(q) or not period.get("start"):
        return False
    return bool(re.search(r"\bano (passado|anterior)\b", q) or years and years != {period["start"][:4], period["end"][:4]})


# ---- plataforma ou campanha citada na pergunta

GOAL = (r"\bmetas\b|objetivo|\b(minha|nossa|cada|sem|nenhuma|alguma) meta\b|\b(dentro|fora|acima|abaixo|perto|longe) da meta\b"
        r"|\b(bat|ating|cumpr|alcanc|defin|cadastr)\w* (a |uma |minha )?meta\b|\bmeta (do mes|mensal)\b"
        r"|\bmeta (de|para|do|da) (roas|cpa|acos|receita|faturamento|vendas|investimento|orcamento|verba)\b")
COMMON_WORDS = {"marca", "produto", "produtos", "loja", "conta", "campanha", "campanhas", "anuncio", "anuncios", "cliente", "clientes"}


def _platforms(q: str, ctx) -> list[dict]:
    """Plataformas citadas, na ordem da pergunta. Sem linha = citada, mas fora do recorte."""
    present = {r["platform"]: r for r in ctx["por_plataforma"]}
    names = {p.name: p.aliases for p in BUILTIN} | {n: () for n in present if n not in {p.name for p in BUILTIN}}
    found = []
    for name, aliases in names.items():
        words = {_norm(name), *(a.replace("_", " ") for a in aliases)}
        short = re.sub(r" (ads|advertising)$", "", _norm(name))
        words |= {short} - {"mercado"}                # "mercado" sozinho pode ser um país ou setor
        if name not in present:
            words -= {"meta"}                         # sem Meta Ads nos dados, "meta" só pode ser um objetivo
        pattern = "|".join(re.escape(w).replace(r"\ ", "[ _-]?") for w in sorted(words, key=len, reverse=True))
        hit = re.search(rf"\b({pattern})\b", q)
        if hit:
            found.append((hit.start(), {"tipo": "plataforma", "nome": name, "linha": present.get(name)}))
    return [e for _, e in sorted(found, key=lambda x: x[0])]


def _campaign(q: str, ctx, platforms: set[str]) -> dict | None:
    """Campanha citada pelo nome inteiro ou por uma palavra que só ela tem ("YouTube", "remarketing")."""
    words = set(re.findall(r"[a-z0-9]+", q))
    taken = {w for p in BUILTIN if p.name in {r["platform"] for r in ctx["por_plataforma"]} for w in p.aliases}
    tokens = {}
    for c in ctx.get("campanhas") or []:
        suffix = f" ({c['plataforma']})"
        if c["campanha"].endswith(suffix) and (not platforms or c["plataforma"] in platforms):      # só as que têm nome próprio
            tokens[c["campanha"]] = {w for w in re.findall(r"[a-z0-9]+", _norm(c["campanha"].removesuffix(suffix))) if len(w) > 3}

    def own(w):
        common = w in COMMON_WORDS and not (w == "marca" and "campanha" in words)
        return not (common or w in MONTHS or w in taken or _metric(w) or any(re.search(p, w) for p, _ in (*ACCOUNT, *INTENTS)))
    best = [(len(t), n) for n, t in tokens.items() if t and t <= words and (len(t) > 1 or own(next(iter(t))))]
    if not best:
        every = [w for t in tokens.values() for w in t]
        best = [(1, n) for n, t in tokens.items() if any(every.count(w) == 1 and own(w) for w in t & words)]
    if not best:
        return None
    name = max(best, key=lambda x: x[0])[1]
    return {"tipo": "campanha", "nome": name, "linha": next(c for c in ctx["campanhas"] if c["campanha"] == name)}


def _entities(q: str, ctx) -> list[dict]:
    if re.search(GOAL, q):
        return []
    plats = _platforms(q, ctx)
    camp = _campaign(q, ctx, {p["nome"] for p in plats if p["linha"]})
    if camp:
        return [camp]
    present = [p for p in plats if p["linha"]]
    return present or plats[:1]


def _about(ent: dict | None, scope: str | None) -> bool:
    """O alerta (ou anomalia) é desta plataforma ou campanha?"""
    return ent is None or scope == ent["nome"] or (ent["tipo"] == "plataforma" and (
        (scope or "").endswith(f"({ent['nome']})") or (scope or "").startswith(f"{ent['nome']} / ")))       # campanha com e sem nome


# ---- meses

_ABBR = "jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov"
_MONTH = re.compile(rf"\b(?:({'|'.join(m for m in MONTHS if len(m) > 3)})|({_ABBR}|dez)(?=/\d)|(?:em|de|para|vs|contra)\s+({_ABBR}))\b"
                    r"(?:\s*(?:de\s+|/)?(20\d\d)\b|\s*(?:de\s+|/)(\d\d)\b)?")            # "novembro de 2025", "nov/25", "em nov 2025"


def _months(q: str) -> list[tuple[int | None, int | None]]:
    """Meses citados: [(mês, ano ou None)]. (None, None) é o último mês dos dados."""
    out = []
    for m in _MONTH.finditer(q):
        year = m.group(4) or m.group(5)
        item = (MONTHS[m.group(1) or m.group(2) or m.group(3)], int(year) % 100 if year else None)
        if item not in out:
            out.append(item)
    if not out and re.search(r"\bmes (passado|anterior)\b|\bultimo mes\b|\b(este|esse|neste|nesse) mes\b", q):
        out.append((None, None))
    return out


def _monthly_rows(ctx, ent: dict | None) -> list[dict]:
    if ent is None:
        return ctx["mensal"]
    data = ctx.get(f"mensal_por_{ent['tipo']}") or {}
    s = next((x for x in data.get("series", []) if x["s"] == ent["nome"]), None)
    if s is None:
        return []
    rows = [{"rotulo": m, **{k: s[k][i] for k in ("receita", "investimento", "roas", "sobra")}} for i, m in enumerate(data["meses"])]
    return [{**r, "acos_pct": r["investimento"] / r["receita"] * 100 if r["receita"] and r["investimento"] is not None else None}
            for r in rows if r["receita"] is not None or r["investimento"] is not None]


def _find_month(rows: list[dict], month: int | None, year: int | None) -> int | None:
    """Posição do mês pedido (o mais recente, se o ano não foi dito); sem mês, a do último."""
    return next((i for i in reversed(range(len(rows))) if month is None or
                 (_month_key(rows[i]["rotulo"])[1] == month and year in (None, _month_key(rows[i]["rotulo"])[0]))), None)


def _who(ent: dict | None) -> str:
    return "" if ent is None else f" em **{ent['nome']}**" if ent["tipo"] == "plataforma" else f" da campanha **{ent['nome']}**"


def _monthly_metric(rows: list[dict], q: str, who: str):
    """Métrica pedida ou, se ela não existe por mês, o ROAS e um aviso."""
    asked, roas = _metric(q), next(m for m in METRICS if m[1] == "roas")
    if asked is None or any(r.get(asked[1]) is not None for r in rows):
        return asked or roas, ""
    if asked[1] == "sobra":
        return roas, f"Falta o custo dos produtos para calcular {asked[3]}{who} por mês."
    return roas, f"Não tenho {asked[3]}{who} por mês. Para ver, escolha o mês no filtro de período no topo da tela e pergunte sem citar o mês."


def _month_key(label: str) -> tuple[int, int]:
    m, y = label.split("/")
    return int(y), MONTHS[m]


WHY = r"por ?que|motivo|causa|explica|explique|o que (houve|aconteceu)"
EACH_MONTH = r"\b(por|cada) mes\b|\bmes a mes\b"
WHICH_MONTH = (r"\b(que|qual|quais) (foi o |foram os |o |os )?mes(es)?\b|\b(melhor|pior)(es)? mes(es)?\b"
               rf"|\bmes(es)? (com|de) (o |a )?({DEGREE}|melhor|pior)\b|{EACH_MONTH}")
FELL = r"cai(u|ram)|queda|diminui(u|ram)|baix(ou|aram)"
ROSE = r"subi(u|ram)|aument(ou|aram)|cresce(u|ram)"
COMPARE = rf"em relacao|compara|\bvs\b|contra|diferenca|{FELL}|{ROSE}"


def month_answer(ctx, q, f: Fmt, ent: dict | None = None) -> str:
    """Um mês contra outro (o citado ou o anterior) e o que mais pesou na diferença."""
    rows = _monthly_rows(ctx, ent)
    who = _who(ent)
    if not rows:
        return f"Não tenho os números por mês{who} neste recorte."
    (_, key, _, name, kind, _), notice = _monthly_metric(rows, q, who)
    value = lambda r: r.get(key)
    picked, intro = [], ""
    for month, year in _months(q):
        hit = _find_month(rows, month, year)
        if hit is None:
            label = metrics.MONTHS_PT[month - 1] + (f"/{year:02d}" if year is not None else "")
            return f"Não há dados de {label}{who} neste recorte. Os dados vão de {rows[0]['rotulo']} a {rows[-1]['rotulo']}."
        picked.append(hit)
    if not picked:                                    # "por que o ROAS caiu?": o mês em que mais caiu (ou subiu)
        steps = [(value(b) - value(a), i + 1) for i, (a, b) in enumerate(zip(rows, rows[1:])) if None not in (value(a), value(b))]
        if not steps:
            return "Não há meses suficientes no recorte para comparar."
        up = re.search(rf"{ROSE}|aument|cresc|melhor", q)
        picked = [(max if up else min)(steps)[1]]
        intro = f"O mês com a maior {'alta' if up else 'queda'} {'da' if name[0] == 'a' else 'do'} {name[2:]} no recorte foi **{rows[picked[0]]['rotulo']}**. "
    if len(picked) > 1:
        before, now = sorted(picked[:2])
    else:
        now = picked[0]
        before = now - 12 if re.search(r"ano (passado|anterior)", q) else now - 1
    cur, prev = rows[now], rows[before] if before >= 0 else None
    a, b = f.show(value(prev), kind) if prev else "—", f.show(value(cur), kind)
    why, compare = re.search(WHY, q), len(picked) > 1 or re.search(COMPARE, q)
    if a == "—" or b == "—":
        text = f"Em **{cur['rotulo']}** {name}{who} foi de **{b}**."
    elif a == b:
        text = f"Em **{cur['rotulo']}** {name}{who} ficou em **{b}**, igual a {prev['rotulo']}."
    else:
        rose = value(cur) > value(prev)
        if why or compare:
            fix = "não caiu: " if rose and re.search(FELL, q) else "não subiu: " if not rose and re.search(ROSE, q) else ""
            text = f"Em **{cur['rotulo']}** {name}{who} {fix}{'subiu' if rose else 'caiu'} de {a} para **{b}** em relação a {prev['rotulo']}."
        else:
            text = f"Em **{cur['rotulo']}** {name}{who} foi de **{b}**, {'acima' if rose else 'abaixo'} de {prev['rotulo']} ({a})."
    lines = [(notice + " O que tenho é o ROAS:\n\n" if notice else "") + intro + text, "", f"### {cur['rotulo']}" + (f" contra {prev['rotulo']}" if prev else "")]
    for _, k, _, label, kd, _ in METRICS:
        if k != key and k in ("receita", "investimento", "roas", "sobra") and cur.get(k) is not None:
            old = f"de {f.show(prev[k], kd)} para " if prev and prev.get(k) is not None else ""
            lines.append(f"- {label[2:3].upper() + label[3:]}: {old}{f.show(cur[k], kd)}")
    if why or compare or ent:
        next_to = prev and now - before == 1
        if ent is None and key == "roas" and next_to:
            lines += _drivers(ctx, cur["rotulo"], f)
        elif prev:
            lines += _who_moved(ctx, ent, prev["rotulo"], cur["rotulo"], key, f)
        y, m = _month_key(cur["rotulo"])
        ym = f"20{y:02d}-{m:02d}"
        odd = [x for x in ctx["anomalias"].get("negativas_por_campanha", []) if x["inicio"][:7] <= ym <= x["fim"][:7] and _about(ent, x["s"])]
        if odd:
            lines += ["", "### Fora do normal nesse mês"] + _anomaly_lines(odd, 3)
    return "\n".join(lines)


def months_ranking(ctx, q, f: Fmt, ent: dict | None = None) -> str:
    """"Em que mês vendi mais?": os meses em ordem da métrica pedida; "quanto gastei por mês?": todos, na ordem do tempo."""
    rows, who = _monthly_rows(ctx, ent), _who(ent)
    if not rows:
        return f"Não tenho os números por mês{who} neste recorte."
    (_, key, _, name, kind, higher), notice = _monthly_metric(rows, q, who)
    if notice:
        return notice
    rows = [r for r in rows if r.get(key) is not None]
    item = lambda r: f"- **{r['rotulo']}**: {f.show(r[key], kind)}" + (f", ROAS de {f.roas(r['roas'])}" if key != "roas" else "")
    if re.search(EACH_MONTH, q):
        return "\n".join([f"{name[0].upper() + name[1:]}{who} por mês:", ""] + [item(r) for r in rows])
    desc = _descending(q, higher)
    rows = sorted(rows, key=lambda r: r[key], reverse=desc)
    return "\n".join([f"**{rows[0]['rotulo']}** foi o mês com {_superlative(name, desc)}{who}: **{f.show(rows[0][key], kind)}**.", "",
                      f"### {'Maiores' if desc else 'Menores'}"] + [item(r) for r in rows[:3]])


def _drivers(ctx, label: str, f: Fmt) -> list[str]:
    m = next((x for x in ctx["variacao_mensal_do_roas"]["meses"] if x["mes"] == label), None)
    if not m or not any(m["responsaveis"].values()):
        return []
    lines = ["", "### O que mais explica a variação do ROAS"]
    for dim, items in m["responsaveis"].items():
        if not items:
            continue
        x = items[0]
        main = "taxa" if abs(x["taxa"] or 0) >= abs(x["mix"] or 0) else "mix"
        why = (f"o ROAS desse segmento foi de {f.roas(x['roas'][0])} para {f.roas(x['roas'][1])}" if main == "taxa"
               else f"a participação no investimento foi de {pt(x['part'][0], 1)}% para {pt(x['part'][1], 1)}%")
        lines.append(f"- **Por {DIM_LABEL.get(dim, dim)}: {x['s']}**: {why} "
                     f"(efeito {'taxa' if main == 'taxa' else 'mix'} de {pt(x[main], 3)} ponto).")
    return lines + ["", "Efeito taxa: o segmento rendeu mais ou menos. Efeito mix: a verba mudou de lugar entre segmentos. "
                    "As dimensões são vistas separadamente; não somam entre si."]


def _who_moved(ctx, ent, before: str, now: str, key: str, f: Fmt) -> list[str]:
    """Campanhas da plataforma (ou plataformas da conta) que mais mudaram entre os dois meses."""
    if ent and ent["tipo"] == "campanha":
        return []
    child = "campanha" if ent else "plataforma"
    names = ([c["campanha"] for c in ctx["campanhas"] if c["plataforma"] == ent["nome"]] if ent
             else [p["platform"] for p in ctx["por_plataforma"]])
    key = key if key in ("receita", "investimento", "sobra") else "receita"
    moved = []
    for n in names:
        rows = {r["rotulo"]: r for r in _monthly_rows(ctx, {"tipo": child, "nome": n})}
        a, b = rows.get(before, {}), rows.get(now, {})
        if None not in (a.get(key), b.get(key)):
            moved.append((abs(b[key] - a[key]), n, a, b))
    label = {"receita": "receita", "investimento": "investimento", "sobra": "sobra"}[key]
    kind = "left" if key == "sobra" else "money"
    moved.sort(key=lambda x: -x[0])
    return (["", f"### Por {child}"] if moved else []) + [
        f"- **{n}**: {label} de {f.show(a[key], kind)} para {f.show(b[key], kind)}, ROAS de {f.roas(a['roas'])} para {f.roas(b['roas'])}"
        for _, n, a, b in moved[:3]]


# ---- ficha de uma plataforma ou campanha

def _share(f: Fmt, share: float) -> str:
    return metrics.share_text(share) if share >= 1 else f.pct(share, 1)


def _margin_text(f: Fmt, v: dict) -> str:
    share = v.get("receita_com_custo_pct")
    if v.get("sobra") is None:
        return (f"Só {_share(f, share)} da receita tem custo dos produtos, então não dá para dizer se houve lucro. Importe o custo que falta."
                if share else "Falta o custo dos produtos, então não dá para dizer se houve lucro.")
    even = f.roas(v.get("roas_de_equilibrio"))
    part = (f" A conta usa só as vendas com custo informado: {_share(f, share)} da receita, com ROAS de {f.roas(v.get('roas_com_custo'))}."
            if share else "")
    if v["sobra"] >= 0:
        return (f"Sobraram **{f.money(v['sobra'])}** depois de pagar os produtos e os anúncios (o ROAS que empata é {even}). "
                f"Taxas do marketplace, frete e impostos não entram nessa conta.{part}")
    return (f"Perdeu **{f.money(-v['sobra'])}**: a margem dos produtos não pagou os anúncios. Para empatar, o ROAS precisa chegar a {even}. "
            f"Taxas do marketplace, frete e impostos ainda não entram nessa conta.{part}")


def entity_card(ctx, q, f: Fmt, ent: dict) -> str:
    r, name = ent["linha"], ent["nome"]
    last = r.get("ultimos_30_dias")
    now = last or r
    when = _dates((ctx.get("rentabilidade_30_dias") or {}).get("periodo") if last else ctx["escopo"].get("periodo"))
    verdict = ""
    if now.get("sobra") is not None and re.search(r"val(e|endo) a pena|compensa|lucr|prejuizo", q):
        verdict = "Sim. " if (now["sobra"] > 0) != bool(re.search(r"prejuizo", q)) else "Não. "
    acos = f", ACoS de {f.pct(r['acos_pct'])}"
    lines = [f"{verdict}**{name}** {when}{' (últimos 30 dias dos dados)' if last else ''}: investimento de {f.money(now['investimento'])}, "
             f"receita de {f.money(now['receita'])}, ROAS de {f.roas(now['roas'])}{'' if last else acos}.", _margin_text(f, now)]
    asked = _metric(q)
    if asked and asked[1] in ("acos_pct", "cpa", "ctr_pct", "conversoes") and r.get(asked[1]) is not None:
        lines.insert(0, f"{asked[3][0].upper() + asked[3][1:]} de **{name}** {_dates(ctx['escopo'].get('periodo'))} foi de "
                        f"**{f.show(r[asked[1]], asked[4])}**.")
    if last:
        left = f", sobra de {f.left(r['sobra'])}" if r.get("sobra") is not None else ""
        lines.append(f"No período todo ({_dates(ctx['escopo'].get('periodo'))}): investimento de {f.money(r['investimento'])}, receita de "
                     f"{f.money(r['receita'])}, ROAS de {f.roas(r['roas'])}{acos}, CPA de {f.money(r['cpa'], 2)}{left}.")
    if ent["tipo"] == "campanha":
        if r.get("classe"):
            lines.append(f"Classe: **{r['classe']}**" + (f" (confiança de {f.pct(r['confianca_pct'], 0)})." if r.get("confianca_pct") else "."))
    else:
        camps = [c for c in ctx.get("campanhas") or [] if c["plataforma"] == name][:5]
        if len(camps) > 1:
            lines += ["", "### Campanhas" + (" nos últimos 30 dias" if last else "")]
            for c in camps:
                v = c.get("ultimos_30_dias") or c
                left = f", sobra de {f.left(v['sobra'])}" if v.get("sobra") is not None else ""
                lines.append(f"- **{c['campanha'].removesuffix(f' ({name})')}**: {f.money(v['investimento'])} investidos, ROAS {f.roas(v['roas'])}{left}"
                             + (f". Classe: {c['classe']}" if c.get("classe") else ""))
    alerts = [a for a in (_sec(ctx, "alertas_abertos_do_workspace") or {}).get("itens") or [] if _about(ent, a.get("entity"))]
    if alerts:
        lines += ["", "### Alertas abertos"] + [f"- **{a['title']}**: {a.get('recommendation') or a.get('evidence') or ''}" for a in alerts[:3]]
    return "\n".join(lines)


def _ranking(rows: list[dict], dim: str, q: str, f: Fmt, month: str | None = None) -> list[str]:
    """Plataformas ou países em ordem da métrica pedida (sem métrica, o ROAS), com a primeira em destaque."""
    metric, notice = _metric(q) or _metric("roas"), ""
    if all(r.get(metric[1]) is None for r in rows):
        why = (f"Falta o custo dos produtos para comparar {metric[3]}" if metric[1] == "sobra" else
               f"Não tenho {metric[3]} de cada {DIM_LABEL[dim]}{' por mês' if month else ''}")
        metric, notice = _metric("roas"), f"{why}. A comparação é pelo ROAS:\n\n"
    _, key, _, name, kind, higher = metric
    # Trocou de métrica: do melhor ROAS para o pior, a não ser que a pergunta seja por quem não dá lucro.
    desc = not re.search(rf"prejuizo|\bperd|{NO_RETURN}", q) if notice else _descending(q, higher)
    known = sorted([r for r in rows if r.get(key) is not None], key=lambda r: r[key], reverse=desc)
    if not known:
        return ["Não há dados de receita e investimento para comparar neste recorte."]
    top = known[0]
    what = (f"o {'melhor' if desc else 'pior'} retorno: ROAS de {f.roas(top[key])}" if key == "roas" else
            f"{_superlative(name, desc)}: **{f.show(top[key], kind)}**")
    share = lambda r: f.pct(r["participacao_invest_pct"]) + " do investimento"
    lines = [notice + (f"Em {month}, " if month else "") + f"**{top[dim]}** {'teve' if month else 'tem'} {what}"
             + (f", com {share(top)}" if top.get("participacao_invest_pct") is not None else "") + ".", "",
             f"### Por {DIM_LABEL[dim]}" + (f" em {month}" if month else "")]
    for r in known:
        cells = [] if key in ("roas", "acos_pct", "cpa") else [f"{name.split(' depois')[0][2:]} {f.show(r[key], kind)}"]
        cells += [f"{k} {f.money(r[k])}" for k in ("receita", "investimento") if month and k != key and r.get(k) is not None]
        cells += [f"{label} {f.show(r[k], kd)}" for k, label, kd in (("roas", "ROAS", "roas"), ("acos_pct", "ACoS", "pct"), ("cpa", "CPA", "cents"))
                  if r.get(k) is not None and (k != "acos_pct" or not month or key == k)]
        cells += [share(r)] if r.get("participacao_invest_pct") is not None else []
        lines.append(f"- **{r[dim]}**: {', '.join(cells)}")
    missing = [r[dim] for r in rows if r.get(key) is None]
    return lines + (["", f"Sem esse número: {', '.join(missing)}."] if missing else [])


ATTRIBUTION = "Cada plataforma atribui conversões pelo próprio modelo; parte da diferença pode ser atribuição."


def best_platform(ctx, q, f: Fmt) -> str:
    rows = [r for r in ctx["por_plataforma"] if r["roas"] is not None]
    if not rows:
        return "Não há dados de receita e investimento por plataforma neste recorte."
    if len(rows) == 1:
        return (f"O filtro atual inclui só **{rows[0]['platform']}** (ROAS de {f.roas(rows[0]['roas'])}, CPA de {f.money(rows[0]['cpa'], 2)}). "
                "Para comparar plataformas, remova o filtro de plataforma no topo da tela.")
    return "\n".join(_ranking(rows, "platform", q, f) + ["", ATTRIBUTION])


def platforms_in_month(ctx, q, f: Fmt, ents: list[dict]) -> str:
    """Plataformas comparadas dentro do mês citado; com mais de um mês, cada uma contra ela mesma."""
    months = _months(q)
    if len(months) > 1:
        return "\n\n".join(month_answer(ctx, q, f, e) for e in ents)
    at = _find_month(ctx["mensal"], *months[0])
    if at is None:
        return month_answer(ctx, q, f)
    label = ctx["mensal"][at]["rotulo"]
    rows = [{"platform": e["nome"], **r} for e in ents for r in _monthly_rows(ctx, e) if r["rotulo"] == label]
    if not rows:
        return f"Não tenho os números de cada plataforma em {label}. Escolha o mês no filtro de período no topo da tela e pergunte sem citar o mês."
    return "\n".join(_ranking(rows, "platform", q, f, label) + ["", ATTRIBUTION])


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
    if not esc.get("campanhas"):
        return "Nenhuma campanha está classificada como Escalar neste recorte. Veja as classes em Detalhamento."
    who = "A **campanha classificada como Escalar** é" if esc["campanhas"] == 1 else f"As **{esc['campanhas']} campanhas classificadas como Escalar** são"
    lines = [f"{who} o melhor destino para mais verba: "
             f"ROAS de {f.roas(esc.get('roas'))} com {f.big(esc.get('investimento'))} investidos no período.", "",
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
    if p.get("campanhas"):
        what = "campanha** está classificada como Pausar: consome" if p["campanhas"] == 1 else "campanhas** estão classificadas como Pausar: consomem"
        lines = [f"**{p['campanhas']} {what} {f.big(p.get('investimento'))} com ROAS de {f.roas(p.get('roas'))}.", "",
                 "### Maiores em investimento"] + _class_list(ctx, "Pausar", f)
    else:
        lines = ["Nenhuma campanha está classificada como Pausar neste recorte."]
    worst = ctx.get("piores_campanhas") or []
    if worst:
        lines += ["", "### Menores ROAS entre campanhas relevantes"] + [
            f"- **{w['campaign']}**: ROAS {f.roas(w['roas'])}, {f.money(w['ad_spend'])} investidos" for w in worst[:3]]
    camps = [(c, c.get("ultimos_30_dias") or c) for c in ctx.get("campanhas") or []]
    if any(v.get("sobra") is not None for _, v in camps):
        losing = sorted(((v["sobra"], c, v) for c, v in camps if (v.get("sobra") or 0) < 0), key=lambda x: x[0])
        when = " nos últimos 30 dias" if any(c.get("ultimos_30_dias") for c, _ in camps) else ""
        lines += ["", f"### Não pagaram o produto e o anúncio{when}"] + ([
            f"- **{c['campanha']}**: perdeu {f.money(-left)}; ROAS {f.roas(_same_rows(v))}, e precisa de {f.roas(v['roas_de_equilibrio'])} para empatar"
            for left, c, v in losing[:5]] or ["- Nenhuma."])
        lines += _without_cost([v for _, v in camps])
    else:
        lines += ["", "Antes de pausar, confira sua margem: ROAS acima de 1x pode dar lucro dependendo do produto."]
    return "\n".join(lines)


def _same_rows(v: dict) -> float | None:
    """ROAS das mesmas vendas do ROAS de equilíbrio (as que têm custo dos produtos)."""
    return v.get("roas_com_custo") or v["roas"]


def _without_cost(rows: list[dict]) -> list[str]:
    n = sum(v.get("sobra") is None for v in rows)
    return ["", f"{n} campanha{'s ficaram' if n > 1 else ' ficou'} fora dessa conta: falta o custo dos produtos."] if n else []


def budget(ctx, q, f: Fmt) -> str:
    p = ctx.get("plano_de_verba") or {}
    if "campanhas" not in p:
        return p.get("mensagem") or "Não há histórico suficiente para recomendar uma divisão da verba."
    lines = [f"Mantendo o mesmo total, mova **{f.money(p['valor_movido'])}** entre as campanhas. Ganho estimado em {p['janela_dias']} dias: "
             f"**{f.money(p['valor_ganho_estimado'])}** de {p['objetivo']} (faixa de 80%: {f.money(p['valor_ganho_minimo'])} a "
             f"{f.money(p['valor_ganho_maximo'])}).", "", "### Mudanças"]
    lines += [f"- **{c['campanha']}**: {f.money(c['investimento_atual'])} → {f.money(c['investimento_sugerido'])} "
              f"({'+' if c['variacao_pct'] > 0 else ''}{pt(c['variacao_pct'], 0)}%)" for c in p["campanhas"]]
    if p.get("ressalva_clientes_novos"):
        lines += ["", p["ressalva_clientes_novos"]]
    lines += ["", f"É uma estimativa a partir do histórico, não de um experimento. {p.get('validacao') or ''} Mude aos poucos e reavalie em duas semanas."]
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
    if len(rows) == 1:
        return f"Os seus dados têm um país só ({rows[0]['country']}), então não há outro para comparar."
    if _metric(q) and re.search(rf"\b({DEGREE}|melhor|pior)", q) and "potencial" not in q:
        return "\n".join(_ranking(rows, "country", q, f))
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


def _anomaly_lines(items: list[dict], n: int) -> list[str]:
    """Uma linha por campanha, com as duas maiores variações."""
    by = {}
    for x in items:
        by.setdefault(x["s"], []).append(x)
    lines = []
    for scope, xs in list(by.items())[:n]:
        top = sorted(xs, key=lambda x: -abs(x["variacao_pct"] or 0))[:2]
        what = "; ".join(f"{x['metrica']} em {x['tipo']} na {x['semana']} ({'+' if (x['variacao_pct'] or 0) > 0 else ''}{pt(x['variacao_pct'] or 0, 0)}%)"
                         for x in top)
        more = f"; e mais {len(xs) - len(top)}" if len(xs) > len(top) else ""
        action = next((f". {x['acao']}" for x in xs if x.get("acao")), "")
        lines.append(f"- **{scope}**: {what}{more}{action}")
    return lines


def anomalies(ctx, q, f: Fmt) -> str:
    a = ctx["anomalias"]
    if "principais" not in a:                 # não avaliado é diferente de "está tudo bem"
        return "Não foi possível procurar anomalias neste recorte. " + (a.get("mensagem") or "Não há histórico suficiente.")
    ent = next((e for e in _entities(q, ctx) if e["linha"]), None)
    months = [m for m in _months(q) if m[0]]
    items = a.get("negativas_por_campanha")
    if items is None:                         # conta com campanhas demais para avaliar uma a uma
        items = [{"s": x["scope"], "metrica": x["metric_label"], "tipo": x["kind"], "semana": x["periodo"], "variacao_pct": x["change_pct"]}
                 for x in a["principais"]]
        months = []
    hit = lambda x: _about(ent, x["s"]) and (not months or any(
        int(x[k][5:7]) == m and y in (None, int(x[k][2:4])) for m, y in months for k in ("inicio", "fim")))
    items = [x for x in items if hit(x)]
    broken = {x["s"] for x in items if x.get("acao")}              # rastreamento que pode ter falhado vem antes: muda o que fazer com o resto
    items.sort(key=lambda x: x["s"] not in broken)
    if ent or months:
        where = (f" em {ent['nome']}" if ent else "") + (" nesse mês" if months else "")
        if not items:
            return f"Nenhuma anomalia negativa{where}."
        return "\n".join([f"Sim. O que saiu do normal para pior{where}, comparado com as semanas anteriores:", ""] + _anomaly_lines(items, 8))
    if not items and not a.get("negativas"):
        return "Nenhuma anomalia negativa detectada neste recorte."
    unit = "por campanha" if len(ctx["por_plataforma"]) == 1 else "por plataforma"
    lines = [f"Sim. Na análise {a.get('granularidade')} {unit} foram {a.get('total')} variações fora do normal, e "
             f"**{a.get('negativas')} são negativas** (as outras não indicam piora). Campanhas que pioraram:", ""]
    return "\n".join(lines + _anomaly_lines(items, 8))


def _sec(ctx, key):
    v = ctx.get(key)
    return v if isinstance(v, dict) and v.get("status") not in ("indisponivel",) else None


def profit(ctx, q, f: Fmt) -> str:
    fin = _sec(ctx, "rentabilidade_30_dias")
    if not fin:
        return "Não consegui calcular a rentabilidade agora. Veja a página Rentabilidade."
    v, when = fin["valores"], _dates(fin.get("periodo") or ctx["escopo"].get("periodo"))
    lines = []
    cover = fin.get("cobertura_pct") or {}
    share, net_share = cover.get("gross_revenue_pct") or 0, cover.get("net_revenue_pct") or 0
    if v.get("net_profit") is not None:
        lines.append(f"O lucro líquido {when} foi de **{f.money(v['net_profit'])}** (margem de {f.pct(v.get('net_margin_pct'))}).")
        if v.get("gross_profit") is not None:
            lines.append(f"Lucro bruto: {f.money(v['gross_profit'])} (margem bruta de {f.pct(v.get('gross_margin_pct'))}).")
        if 0 < net_share < 99.5:
            lines.append(f"A conta usa só as vendas com todos os custos: {f.pct(net_share, 0)} da receita.")
    elif v.get("after_media") is not None:
        left = v["after_media"]
        media = f"{f.money(v['ad_spend'])} de mídia" if share >= 99.5 else "a mídia das mesmas linhas"
        sign = (f"{when[0].upper() + when[1:]} sobraram **{f.money(left)}** depois de pagar os produtos e os anúncios" if left >= 0 else
                f"{when[0].upper() + when[1:]} a margem dos produtos não pagou os anúncios: faltaram **{f.money(-left)}**")
        lines.append(f"{sign} (lucro bruto de {f.money(v['gross_profit'])} menos {media}). "
                     "Ainda faltam taxas do marketplace, frete e impostos, que o arquivo não traz.")
        if share < 99.5:
            lines.append(f"A conta usa só as linhas com custo dos produtos: {f.pct(share, 0)} da receita, com ROAS de {f.roas(v.get('roas_com_custo'))}.")
    else:
        lines.append(f"Não dá para dizer se houve lucro: só {_share(f, share)} da receita {when} tem custo dos produtos." if share else
                     "Não dá para calcular lucro: o arquivo importado não traz custo dos produtos nem outros custos.")
        if v.get("media_result") is not None:
            lines.append(f"O **resultado sobre a mídia** (receita − investimento) {when} foi de **{f.money(v['media_result'])}**, "
                         f"com ROI de mídia de {f.pct(v.get('media_roi_pct'))}. Isso não é lucro.")
    even = f" (com a margem dos seus produtos, {f.roas(v['breakeven_roas'])} já empata)" if v.get("breakeven_roas") is not None else ""
    lines.append(f"Receita {f.money(v.get('revenue'))}, investimento {f.money(v.get('ad_spend'))}, ROAS {f.roas(v.get('roas'))}{even}, "
                 f"CPA {f.money(v.get('cpa'), 2)}, ticket médio {f.money(v.get('avg_ticket'), 2)}.")
    if "cac" in q:
        cac = (f"O CAC {when} foi de **{f.money(v['cac'], 2)}**." if v.get("cac") is not None else
               "CAC indisponível: o arquivo não traz a coluna de novos clientes.")
        if "lucro" not in q and "margem" not in q:
            return cac + f" Para comparação, o CPA foi de {f.money(v.get('cpa'), 2)}."
        lines.append(cac)
    ch = fin.get("variacao_pct_vs_anterior") or {}
    if ch.get("revenue_pct") is not None:
        before = fin.get("periodo_anterior")                 # texto ("dez/25 vs. nov/25") quando a comparação é entre meses
        lines.append((f"Comparando {before}" if isinstance(before, str) else
                      f"Em relação aos {'30 dias anteriores' if fin.get('periodo') else 'dias anteriores, em período igual'}") + f": receita {pt(ch['revenue_pct'], 1)}%"
                     + (f", investimento {pt(ch['ad_spend_pct'], 1)}%." if ch.get("ad_spend_pct") is not None else "."))
    if v.get("net_profit") is None:
        lines += ["", "Para ver o lucro líquido, importe uma coluna de outros custos (taxas, frete e impostos)." if v.get("after_media") is not None
                  else "Importe o custo dos produtos que falta para ver a sobra e o ROAS que empata." if share
                  else "Para incluir lucro e margem, importe colunas de custo dos produtos e outros custos."]
    return "\n".join(lines)


LAST_30 = r"\b(30|trinta) dias\b"


def metric_now(ctx, q, f: Fmt) -> str:
    """"Qual meu ACoS?": o valor do recorte e o de cada plataforma."""
    _, key, kpi, name, kind, higher = _metric(q)
    fin = _sec(ctx, "rentabilidade_30_dias") or {}
    v = (fin.get("valores") or {}).get(kpi) if re.search(LAST_30, q) and fin.get("periodo") else None
    last = v is not None
    v, when = (v, fin["periodo"]) if last else (ctx["kpis_do_periodo"].get(kpi), ctx["escopo"].get("periodo"))
    if v is None:
        return f"Os dados deste recorte não permitem calcular {name}."
    lines = [f"{name[0].upper() + name[1:]} {_dates(when)} foi de **{f.show(v, kind)}**."]
    if key == "acos_pct":
        lines.append("ACoS é o investimento dividido pela receita: quanto menor, melhor.")
    if not last and fin.get("periodo") and re.search(LAST_30, q):
        lines.append(f"Esse valor é do período todo: não tenho {name} só dos últimos 30 dias.")
    rows = sorted([r for r in ctx["por_plataforma"] if r.get(key) is not None], key=lambda r: -r[key] if higher else r[key])
    if len(rows) > 1 and not last:
        lines += ["", "### Por plataforma"] + [f"- **{r['platform']}**: {f.show(r[key], kind)}" for r in rows]
    return "\n".join(lines)


def extremes(ctx, q, f: Fmt) -> str:
    """Campanhas em ordem da métrica pedida. Sem métrica, pelo que sobra; sem custo dos produtos na maior parte da receita, pelo ROAS."""
    camps, asked = ctx.get("campanhas") or [], _metric(q)
    bad = not _descending(q, True)

    def has_cost(get):
        views = [get(c) or {} for c in camps]
        sold = lambda vs: sum(v.get("receita") or 0 for v in vs)
        return 0 < sold(views) * MIN_COST_COVERAGE / 100 <= sold(v for v in views if v.get("sobra") is not None)
    other = asked if asked and asked[1] != "sobra" else None
    by_left = not other and has_cost(lambda c: c)
    key = other[1] if other else "sobra" if by_left else "roas"
    desc = _descending(q, other[5]) if other else not bad
    rank = lambda get: sorted([c for c in camps if (get(c) or {}).get(key) is not None], key=lambda c: get(c)[key], reverse=desc)
    rows = rank(lambda c: c)
    if len(rows) < 2:
        return "Não há campanhas suficientes neste recorte para comparar."
    word, total = "pior" if bad else "melhor", ctx.get("campanhas_total") or len(camps)
    among = f", entre as {len(camps)} com maior investimento" if total > len(camps) else ""
    period = _dates(ctx["escopo"].get("periodo"))

    def line(c, v):
        if other and key not in ("roas", "investimento"):
            return f"{other[3].split(' depois')[0][2:]} de {f.show(v[key], other[4])}, ROAS de {f.roas(v['roas'])} com {f.money(v['investimento'])} investidos"
        if not by_left:
            return f"ROAS de {f.roas(v['roas'])} com {f.money(v['investimento'])} investidos"
        money = f"perdeu {f.money(-v['sobra'])}" if v["sobra"] < 0 else f"sobraram {f.money(v['sobra'])}"
        return f"{money} depois de pagar os produtos e os anúncios; ROAS de {f.roas(_same_rows(v))}, e {f.roas(v['roas_de_equilibrio'])} empata"
    which = f"campanha com {_superlative(other[3], desc)}" if other else f"{word} campanha"
    lines = [f"A {which} {period}{among} é **{rows[0]['campanha']}**: {line(rows[0], rows[0])}."]
    recent = rank(lambda c: c.get("ultimos_30_dias"))
    if recent and (not by_left or has_cost(lambda c: c.get("ultimos_30_dias"))):
        r = recent[0]
        same = "continua sendo ela" if r["campanha"] == rows[0]["campanha"] else f"é **{r['campanha']}**"
        lines.append(f"Nos últimos 30 dias {same}: {line(r, r['ultimos_30_dias'])}.")
    title = ("Maiores" if desc else "Menores") if other else "Piores" if bad else "Melhores"
    lines += ["", f"### {title} {period}"] + [f"- **{c['campanha']}**: {line(c, c)}" for c in rows[:3]]
    if by_left:
        lines += _without_cost(camps)
    elif not other:
        some = any(c.get("sobra") is not None or c.get("receita_com_custo_pct") for c in camps)
        lines += ["", ("Falta o custo dos produtos em boa parte das vendas" if some else "O arquivo não traz custo dos produtos")
                  + ", então a comparação é pelo ROAS."]
    return "\n".join(lines)


def daily_forecast(ctx, q, f: Fmt) -> str:
    fc = _sec(ctx, "previsao_diaria_30_dias")
    if not fc or "metricas" not in fc:
        return (fc or {}).get("mensagem") or "Não há histórico suficiente para a previsão diária."
    last = "/".join(reversed(str(fc.get("a_partir_de") or "").split("-")))
    lines = [f"### Próximos {fc['horizonte_dias']} dias (depois de {last})"]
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
    if d.get("after_media") is not None:
        lines.append(f"- Sobra prevista depois de pagar os produtos e os anúncios: {f.money(d['after_media'])}.")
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
    ent = next((e for e in _entities(q, ctx) if e["linha"]), None)
    if ent:
        items = [a for a in al["itens"] if _about(ent, a.get("entity"))]
        if not items:
            return f"Nenhum dos {len(al['itens'])} alertas mais importantes é de {ent['nome']}. A lista completa está na página Alertas."
    lines = [f"Há {plural(al['total_abertos'], 'alerta aberto', 'alertas abertos')}" + (f"; os de {ent['nome']}:" if ent else ". Os principais:"), ""]
    for a in items[:5]:
        lines.append(f"- **{kind.get(a['kind'], a['kind'])} · {a['title']}** ({a['priority_label']}): {a.get('evidence') or ''} "
                     f"Recomendação: {a.get('recommendation') or '—'}")
    lines += ["", "Riscos são projeções, não prejuízo confirmado. Detalhes e histórico na página Alertas."]
    return "\n".join(lines)


def goals(ctx, q, f: Fmt) -> str:
    gs = _sec(ctx, "metas_do_workspace")
    if not gs or not gs.get("itens"):
        return "Nenhuma meta cadastrada." + _page(" Cadastre na página Metas.")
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
    return "\n".join(lines)


# Respondem pela conta inteira, mesmo que a pergunta cite uma plataforma ou um mês.
ACCOUNT = [
    (r"proxim[oa]s? (7|15|30|trinta) dias|vou (ter|dar) (lucro|prejuizo)|lucr.*\b(mes que vem|proximo mes)\b|faturar\b|vou vender|previsao (diaria|de 30)", daily_forecast),
    (r"previs|proxim[oa]s? (3|tres|mes|meses)\b|\bmes que vem\b|projec|futuro", forecast),
    (r"alertas? (abert|ativ)|quais alertas|oportunidades? (abert|ativ|detect)|riscos?\b", open_alerts),
    (r"anomal|alerta|fora do normal|estranh", anomalies),
    (r"perdendo forca|desgast|cansad|fadiga|satura", worn_out),
    (r"(redistribui|dividir|realoca|mover|plano).*(verba|orcamento)|(verba|orcamento).*(redistribui|dividir|realoca)", budget),
]
INTENTS = [
    (r"(pior|melhor)(es)?\b.*campanha|campanhas?\b.*(pior|melhor|lucr|prejuizo|perd\w+ dinheiro)|"
     rf"campanhas?\b.*{NO_RETURN}", extremes),
    (r"sem (gerar )?retorno|desperdi|consumindo|pausar|parar|cortar|piores", pause),
    (r"escalar|investir mais|mais verba|onde (devo )?investir|aumentar (a )?verba", invest_more),
    (r"(qua(l|is)|melhor|pior).*(plataforma|cana(l|is)\b)|plataforma.*(melhor|pior|retorno)", best_platform),
    (rf"(?=.*({'|'.join(m[0] for m in METRICS)})).*(\bcampanhas?\b.*\b({DEGREE})\b|\b({DEGREE})\b.*\bcampanhas?\b)", extremes),
    (r"pais\b|paises|potencial de crescimento|\bmercados?\b", countries),
    (rf"({WHY}).*(roas|retorno|receita|cpa|acos|ctr|{FELL}|{ROSE})|({FELL}|{ROSE}).*(roas|receita)"
     rf"|\b(roas|receita|faturamento|vendas)\b.*\b({FELL}|{ROSE})", month_answer),
    (r"lucr|margem|rentabil|prejuizo|\bcac\b|ticket medio|\broi\b|resultado sobre|equilibrio|sobr(a|ou)\b", profit),
    (r"resumo|visao geral|como (estamos|estou|vamos|vai|vao|anda|andam)\b|desempenho|indicador|\bkpis?\b", summary),
    ("|".join(m[0] for m in METRICS), metric_now),
]


WHOLE_PERIOD = "\n\nEsta resposta vale para o período todo do recorte. Para ver só {}, use o filtro de período no topo da tela."


def _match(table, q):
    return next((fn for pattern, fn in table if re.search(pattern, q)), None)


def _reply(ctx, q: str, f: Fmt) -> str | None:
    """Texto da resposta, ou None quando a pergunta não foi reconhecida."""
    if re.search(GOAL, q):
        return goals(ctx, q, f)
    if re.search(r"\b(qual|quais|que) ((e|sao|foi|foram|o|os|meus?) )*produtos?\b", q):       # os dados chegam aqui por campanha
        return None
    ents, months = _entities(q, ctx), _months(q)
    fn = _match(ACCOUNT, q)
    if _other_period(q, ctx):
        if fn is anomalies:
            return "Não separo por dia ou semana aqui. A lista vale para o período todo do recorte e diz a semana de cada item.\n\n" + fn(ctx, q, f)
        if not fn and _match(INTENTS, q) not in (invest_more, pause):
            return None
    if fn:
        text = fn(ctx, q, f)
        if fn in (forecast, daily_forecast, budget) and ents:
            text += f"\n\nEsta resposta vale para todas as campanhas do recorte. Para ver só {ents[0]['nome']}, use os filtros no topo da tela."
        return text
    if ents and not ents[0]["linha"]:
        return f"Não há dados de **{ents[0]['nome']}** neste recorte. Confira a plataforma e o período nos filtros do topo da tela."
    which_month = not months and re.search(WHICH_MONTH, q)
    if len(ents) > 1:
        if which_month:
            return "\n\n".join(months_ranking(ctx, q, f, e) for e in ents)
        return platforms_in_month(ctx, q, f, ents) if months else best_platform({**ctx, "por_plataforma": [e["linha"] for e in ents]}, q, f)
    if which_month:
        return months_ranking(ctx, q, f, ents[0] if ents else None)
    fn = _match(INTENTS, q)
    if ents:
        return month_answer(ctx, q, f, ents[0]) if months or fn is month_answer else entity_card(ctx, q, f, ents[0])
    if months and fn is best_platform and len(ctx["por_plataforma"]) > 1:
        return platforms_in_month(ctx, q, f, [{"tipo": "plataforma", "nome": p["platform"]} for p in ctx["por_plataforma"]])
    if months and fn in (extremes, pause, invest_more, best_platform, countries):
        return fn(ctx, q, f) + WHOLE_PERIOD.format("o mês")
    if fn in (best_platform, countries, summary) and re.search(LAST_30, q) and (_sec(ctx, "rentabilidade_30_dias") or {}).get("periodo"):
        return fn(ctx, q, f) + WHOLE_PERIOD.format("os últimos 30 dias")
    if months:
        return month_answer(ctx, q, f)
    if fn is None and re.search(r"\bmeta\b", q):
        return goals(ctx, q, f)
    return fn(ctx, q, f) if fn else None


def respond(ctx: dict, question: str) -> tuple[str, str]:
    """(texto, situação). Situação: rules = calculado dos dados; no_data e not_understood não trazem número nenhum."""
    if "kpis_do_periodo" not in ctx:
        return ctx.get("observacao") or "Não há dados para responder.", "no_data"
    text = _reply(ctx, _norm(question), Fmt(ctx))
    if text is None:
        return "\n".join([UNKNOWN_PERIOD if _other_period(_norm(question), ctx) else UNKNOWN] + [f"- {s}" for s in SUGGESTIONS]), "not_understood"
    absent = [p["nome"] for p in _platforms(_norm(question), ctx) if not p["linha"]] if _entities(_norm(question), ctx) else []
    notes = _caveats(ctx) + [f"Não há dados de {n} neste recorte." for n in absent if n not in text]
    return text + ("\n\n" + " ".join(notes) if notes else ""), "rules"


def answer(ctx: dict, question: str) -> str:
    return respond(ctx, question)[0]
