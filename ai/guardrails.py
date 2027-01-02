"""Verificação de números nas respostas do LLM.

Regra: cada número citado precisa ser um ARREDONDAMENTO de um número do mesmo
TIPO presente no contexto:
  - "4,88x"           → só valores de ROAS
  - "3,85%"           → só percentuais (CTR, participação, variação, erro...)
  - "US$ 11,1 mi"     → só valores monetários
  - número sem marca  → qualquer número do contexto
A tolerância é meia unidade da última casa escrita ("4,9x" aceita 4,85–4,95;
"US$ 54,2 mi" aceita 54,15–54,25 mi). Contas novas (diferenças, razões) não
passam: o prompt pede que o modelo use os números do contexto.

Limitação: confirma que o número existe no contexto, não que foi atribuído ao
item certo. Pega o erro mais grave e comum, o número inventado.
"""
from __future__ import annotations

import bisect
import re

IGNORE_SMALL_INT = 31          # "3 meses", "top 5", "dia 12"
_CURRENCY = r"(?:US\$|R\$|€|£|USD|BRL|EUR)\s?"
_NUM = re.compile(
    r"(?P<cur>" + _CURRENCY + r")?(?<![\w/,.])(?P<n>-?\d{1,3}(?:\.\d{3})+(?:,\d+)?|-?\d+(?:[.,]\d+)?)"
    r"\s*(?P<suf>%|x\b|vezes\b|mi\b|mil\b|milh[õo]es\b|bi\b|k\b|pontos?\b|p\.p\.)?", re.IGNORECASE)
_YEAR = re.compile(r"^(19|20)\d{2}$")
_DATE = re.compile(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b|\b\d{4}-\d{2}(?:-\d{2})?\b|\b[a-zç]{3}/\d{2}\b", re.IGNORECASE)

KEY_TYPES = [  # (padrão na chave do contexto, tipo)
    (re.compile(r"_pct$"), "pct"),          # antes do resto: "breakeven_roas_pct" é uma variação em %, não um ROAS
    (re.compile(r"roas", re.I), "roas"),
    (re.compile(r"pct|ctr|acos|change|share|part|mape|erro|acuracia|accuracy|f1|silhouette|variacao", re.I), "pct"),
    (re.compile(r"invest|receita|revenue|spend|cpa|cpc|impact|previsto|minimo|maximo|min_spend|value|expected|valor|sobra|after_media", re.I), "money"),
]


def _parse(raw: str) -> tuple[float | None, int]:
    """Valor e nº de casas decimais escritas (para a tolerância de arredondamento)."""
    s = raw
    if re.fullmatch(r"-?\d{1,3}(\.\d{3})+(,\d+)?", s):      # 1.234.567,89
        s = s.replace(".", "")
    decimals = len(s.split(",")[1]) if "," in s else (len(s.split(".")[1]) if "." in s else 0)
    try:
        return float(s.replace(",", ".")), decimals
    except ValueError:
        return None, 0


def extract_numbers(text: str) -> list[dict]:
    out = []
    for m in _NUM.finditer(_DATE.sub(" ", text)):
        raw, cur, suf = m.group("n"), m.group("cur"), (m.group("suf") or "").lower()
        if _YEAR.match(raw):
            continue
        v, dec = _parse(raw)
        if v is None:
            continue
        scale = 1.0
        if suf in ("mi", "milhões", "milhoes"):
            scale = 1e6
        elif suf in ("mil", "k"):
            scale = 1e3
        elif suf == "bi":
            scale = 1e9
        kind = ("roas" if suf in ("x", "vezes") else "pct" if suf in ("%", "p.p.") else
                "money" if cur or scale > 1 else "plain")
        if kind == "plain" and float(v).is_integer() and abs(v) <= IGNORE_SMALL_INT:
            continue
        out.append({"text": m.group(0).strip(), "value": v * scale, "tol": 0.5 * 10 ** -dec * scale + 1e-9, "kind": kind})
    return out


def _key_type(key: str | None) -> str | None:
    if not key:
        return None
    for pat, t in KEY_TYPES:
        if pat.search(key):
            return t
    return None


def build_index(ctx) -> dict[str, list[float]]:
    idx = {"roas": set(), "pct": set(), "money": set(), "plain": set()}

    def add(v, t):
        idx["plain"].add(v)
        if t:
            idx[t].add(v)
            if t == "pct":
                idx["pct"].add(v * 100)     # frações (0,954 → 95,4%)

    def walk(o, key=None):
        if isinstance(o, bool) or o is None:
            return
        if isinstance(o, (int, float)):
            add(float(o), _key_type(key))
        elif isinstance(o, str):
            for n in extract_numbers(o):          # números dentro de textos (recomendações, motivos)
                add(n["value"], None if n["kind"] == "plain" else n["kind"])
        elif isinstance(o, dict):
            # em {"change_pct": {"revenue": -24.9, "roas": -14.7}} tudo é percentual, seja qual for a chave de dentro
            percent = bool(key) and key.endswith("_pct")
            for k, v in o.items():
                walk(v, key if percent or not _key_type(k) else k)
        elif isinstance(o, (list, tuple)):
            for v in o:
                walk(v, key)

    walk(ctx)
    for k in idx:
        idx[k] |= {abs(v) for v in idx[k]}
    return {k: sorted(v) for k, v in idx.items()}


def _found(values: list[float], v: float, tol: float) -> bool:
    i = bisect.bisect_left(values, v - tol)
    return i < len(values) and values[i] <= v + tol


def check(answer: str, ctx=None, index: dict | None = None) -> dict:
    index = index if index is not None else build_index(ctx)
    cited = extract_numbers(answer)
    unsupported = [n["text"] for n in cited if not (_found(index[n["kind"]], n["value"], n["tol"])
                                                   or _found(index[n["kind"]], abs(n["value"]), n["tol"]))]
    return {"cited": len(cited), "unsupported": unsupported, "ok": not unsupported}
