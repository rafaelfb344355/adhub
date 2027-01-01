"""Tratamento e padronização de arquivos de campanhas.

Módulo independente: não importa Flask nem banco. Recebe bytes + nome do
arquivo e devolve um DataFrame no esquema padronizado e um ImportReport.

Esquema de saída (uma linha por registro):
    date, platform, campaign_type, industry, country, campaign_name,
    impressions, clicks, ad_spend, conversions, revenue,
    ctr, cpc, cpa, roas, source_row

Regras importantes:
- Ausente != zero. Valores ausentes ficam NaN; métricas derivadas com
  denominador ausente ou zero ficam NaN (a interface mostra "—").
- CTR é sempre recalculado em percentual: (clicks / impressions) * 100.
- Métricas derivadas vindas do arquivo (CTR, CPC, CPA, ROAS) são ignoradas
  e recalculadas a partir dos valores brutos.
"""
from __future__ import annotations

import csv
import difflib
import io
import json
import re
import unicodedata
import zipfile
from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd

# --------------------------------------------------------------------------- #
# Configuração
# --------------------------------------------------------------------------- #

SUPPORTED_EXTENSIONS = {"csv", "tsv", "txt", "xlsx", "json"}
MAX_ROWS = 500_000
MAX_XLSX_UNCOMPRESSED = 200 * 1024 * 1024  # proteção contra zip bomb
MAX_XLSX_RATIO = 100

REQUIRED = ("date", "platform", "ad_spend")
DIMENSIONS = ("campaign_type", "industry", "country")
METRICS = ("impressions", "clicks", "ad_spend", "conversions", "revenue")
# Opcionais para a análise financeira: só são usados quando o arquivo os traz (nunca viram zero).
FINANCE = ("cogs", "other_costs", "new_customers")
NUMERIC = METRICS + FINANCE
INTEGER_METRICS = ("impressions", "clicks")
OPTIONAL_TEXT = ("campaign_name", "currency", "product")
DERIVED = ("ctr", "cpc", "cpa", "roas")
NOT_INFORMED = "Não informado"
DEFAULT_CURRENCY = "BRL"

# Sinônimos já normalizados (minúsculas, sem acento, separador "_").
COLUMN_SYNONYMS: dict[str, list[str]] = {
    "date": ["date", "data", "dia", "day", "data_do_relatorio", "report_date", "reporting_date",
             "data_da_campanha", "periodo", "period", "date_start", "data_inicio"],
    "platform": ["platform", "plataforma", "canal", "channel", "rede", "network", "ad_platform",
                 "midia", "media", "source", "fonte", "publisher_platform"],
    "campaign_type": ["campaign_type", "tipo_de_campanha", "tipo_campanha", "tipo", "type",
                      "campaign_objective", "objetivo", "objective", "formato", "format",
                      "advertising_channel_type"],
    "industry": ["industry", "setor", "segmento", "segment", "vertical", "nicho", "ramo",
                 "industria", "sector"],
    "country": ["country", "pais", "country_name", "pais_de_veiculacao", "regiao", "region",
                "location", "localizacao", "geo"],
    "campaign_name": ["campaign_name", "campaign", "campanha", "nome_da_campanha", "nome_campanha",
                      "campaign_id", "id_da_campanha", "ad_campaign"],
    "impressions": ["impressions", "impressoes", "impr", "imps", "impressoes_totais", "views_impressions"],
    "clicks": ["clicks", "cliques", "clique", "click", "link_clicks", "cliques_no_link", "clicks_all"],
    "ad_spend": ["ad_spend", "spend", "investimento", "gasto", "gastos", "custo", "cost",
                 "valor_gasto", "valor_investido", "amount_spent", "valor_usado", "custo_total",
                 "total_cost", "investimento_total", "verba", "budget_spent"],
    "conversions": ["conversions", "conversoes", "conversao", "conv", "results", "resultados",
                    "purchases", "compras", "leads", "total_conversions"],
    "revenue": ["revenue", "receita", "faturamento", "conversion_value", "valor_de_conversao",
                "valor_conversao", "purchase_value", "valor_das_compras", "receita_total",
                "total_revenue", "vendas", "sales", "conv_value"],
    "currency": ["currency", "moeda", "currency_code", "codigo_moeda"],
    # Financeiro opcional. "custo" sozinho continua sendo investimento em mídia.
    "cogs": ["cogs", "cmv", "cpv", "custo_produtos", "custo_dos_produtos", "custo_de_produtos", "custo_mercadoria",
             "custo_das_mercadorias", "custo_mercadorias_vendidas", "cost_of_goods", "cost_of_goods_sold", "product_cost"],
    "other_costs": ["other_costs", "outros_custos", "custos_operacionais", "operating_costs", "taxas", "fees",
                    "frete", "shipping_cost", "custos_adicionais"],
    "new_customers": ["new_customers", "novos_clientes", "clientes_novos", "first_time_customers", "primeiras_compras",
                      "new_buyers"],
    "product": ["product", "produto", "sku", "servico", "service", "produto_servico", "item", "product_name",
                "nome_do_produto", "linha_de_produto"],
    # Derivadas: reconhecidas apenas para serem ignoradas (recalculadas).
    "ctr": ["ctr", "taxa_de_cliques", "click_through_rate", "ctr_percent", "ctr_pct"],
    "cpc": ["cpc", "custo_por_clique", "cost_per_click", "cpc_medio", "avg_cpc"],
    "cpa": ["cpa", "custo_por_aquisicao", "custo_por_conversao", "cost_per_conversion",
            "cost_per_acquisition", "custo_por_resultado", "cost_per_result"],
    "roas": ["roas", "retorno_sobre_investimento_em_anuncios", "return_on_ad_spend",
             "purchase_roas", "roas_de_compras"],
}

# Plataformas: catálogo em services/platforms.py (nativas + as cadastradas em cada workspace).
from services.platforms import BUILTIN, BUILTIN_ALIASES as PLATFORM_ALIASES, Resolver  # noqa: E402

SUPPORTED_PLATFORMS = tuple(p.name for p in BUILTIN)

MISSING_TOKENS = {"", "-", "--", "—", "na", "n/a", "nan", "null", "none", "nd", "n.d.", "#n/d", "#n/a"}

CURRENCY_ALIASES = {"r$": "BRL", "brl": "BRL", "real": "BRL", "reais": "BRL",
                    "us$": "USD", "usd": "USD", "$": "USD", "dolar": "USD", "dollar": "USD",
                    "eur": "EUR", "€": "EUR", "euro": "EUR", "gbp": "GBP", "£": "GBP"}


INVALID = "__invalid__"  # sentinela: valor presente mas ilegível (diferente de ausente)


class ImportError_(Exception):
    """Erro que impede a importação inteira (formato ilegível, colunas obrigatórias ausentes...)."""


# --------------------------------------------------------------------------- #
# Relatório
# --------------------------------------------------------------------------- #

@dataclass
class ImportReport:
    filename: str
    file_format: str = ""
    status: str = "failed"           # success | partial | failed
    rows_total: int = 0
    rows_imported: int = 0
    rows_dropped: int = 0
    drop_reasons: list[dict] = field(default_factory=list)   # {reason, count, rows:[...]}
    columns_identified: list[dict] = field(default_factory=list)  # {source, target, method}
    columns_ignored: list[str] = field(default_factory=list)
    derived_recalculated: list[str] = field(default_factory=list)
    missing_required: list[str] = field(default_factory=list)
    missing_optional: list[str] = field(default_factory=list)
    separator: str | None = None
    encoding: str | None = None
    decimal_mark: str | None = None
    date_order: str | None = None
    currency: str = DEFAULT_CURRENCY
    currency_assumed: bool = True
    period_start: str | None = None
    period_end: str | None = None
    platforms: dict = field(default_factory=dict)
    unknown_platforms: list[dict] = field(default_factory=list)   # [{value, rows}] para o usuário mapear
    currencies: dict = field(default_factory=dict)                 # moeda -> linhas (quando o arquivo informa)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    preview: list[dict] = field(default_factory=list)   # primeiras linhas já padronizadas
    file_size: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------- #
# Utilidades
# --------------------------------------------------------------------------- #

def normalize_token(text) -> str:
    """'Data do Relatório ' -> 'data_do_relatorio'."""
    s = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")
    return s


def _is_missing(v) -> bool:
    if v is None:
        return True
    if isinstance(v, float) and np.isnan(v):
        return True
    if isinstance(v, str) and v.strip().lower() in MISSING_TOKENS:
        return True
    return False


def safe_div(num, den, scale: float = 1.0):
    """Divisão vetorizada: denominador ausente ou zero -> NaN (nunca inf nem 0 inventado)."""
    num = pd.to_numeric(num, errors="coerce")
    den = pd.to_numeric(den, errors="coerce")
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.where((den > 0) & num.notna() & den.notna(), num / den * scale, np.nan)
    return pd.Series(out, index=num.index if hasattr(num, "index") else None, dtype="float64")


# --------------------------------------------------------------------------- #
# Leitura
# --------------------------------------------------------------------------- #

def _decode(raw: bytes) -> tuple[str, str]:
    for enc in ("utf-8-sig", "utf-16"):
        try:
            text = raw.decode(enc)
            if enc == "utf-16" and not raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
                continue
            return text, "utf-8" if enc == "utf-8-sig" else enc
        except UnicodeDecodeError:
            continue
    return raw.decode("cp1252", errors="replace"), "cp1252"


def detect_separator(text: str) -> str:
    """Escolhe o separador mais consistente nas primeiras linhas (fora de aspas)."""
    lines = [ln for ln in text.splitlines()[:50] if ln.strip()]
    if not lines:
        raise ImportError_("O arquivo está vazio.")
    sample = "\n".join(lines)
    try:
        sniffed = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        sniffed = None

    best, best_score = None, -1.0
    for sep in ("\t", ";", ",", "|"):
        counts = [len(row) for row in csv.reader(io.StringIO(sample), delimiter=sep)]
        if not counts or counts[0] < 2:
            continue
        header_cols = counts[0]
        consistency = sum(c == header_cols for c in counts) / len(counts)
        score = consistency * 100 + header_cols
        if score > best_score:
            best, best_score = sep, score
    if best is None:
        if sniffed:
            return sniffed
        raise ImportError_("Não foi possível identificar o separador. Use vírgula, ponto e vírgula ou tabulação.")
    return best


def _check_xlsx_safety(raw: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            total = sum(i.file_size for i in zf.infolist())
            if total > MAX_XLSX_UNCOMPRESSED or total > MAX_XLSX_RATIO * max(len(raw), 1):
                raise ImportError_("A planilha descompactada é grande demais para ser processada com segurança.")
    except zipfile.BadZipFile as exc:
        raise ImportError_("O arquivo .xlsx está corrompido ou não é uma planilha válida.") from exc


def read_raw(raw: bytes, filename: str, report: ImportReport) -> pd.DataFrame:
    """Lê o arquivo como texto/objeto, sem converter tipos (a conversão vem depois)."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in SUPPORTED_EXTENSIONS:
        raise ImportError_(f"Formato .{ext or '?'} não suportado. Use CSV, TSV, TXT, XLSX ou JSON.")
    report.file_format = ext
    if not raw:
        raise ImportError_("O arquivo está vazio.")

    if ext == "xlsx":
        _check_xlsx_safety(raw)
        try:
            df = pd.read_excel(io.BytesIO(raw), engine="openpyxl", dtype=object)
        except Exception as exc:  # openpyxl lança vários tipos
            raise ImportError_(f"Não foi possível ler a planilha: {exc}") from exc
        report.decimal_mark = "nativo (xlsx)"
        df = df.dropna(how="all")
    elif ext == "json":
        text, report.encoding = _decode(raw)
        df = _read_json(text)
    else:
        text, report.encoding = _decode(raw)
        sep = "\t" if ext == "tsv" else detect_separator(text)
        report.separator = {"\t": "tabulação", ";": "ponto e vírgula", ",": "vírgula", "|": "barra vertical"}[sep]
        try:
            df = pd.read_csv(io.StringIO(text), sep=sep, dtype=str, keep_default_na=False,
                             skip_blank_lines=True, engine="python")
        except Exception as exc:
            raise ImportError_(f"Não foi possível ler o arquivo de texto: {exc}") from exc

    if df.empty or len(df.columns) == 0:
        raise ImportError_("O arquivo não contém linhas de dados.")
    if len(df) > MAX_ROWS:
        raise ImportError_(f"O arquivo tem {len(df):,} linhas; o limite por importação é {MAX_ROWS:,}.")
    # Linha no arquivo original (cabeçalho = linha 1) para o relatório.
    df = df.reset_index(drop=True)
    df["__row"] = np.arange(len(df)) + (2 if ext in ("csv", "tsv", "txt", "xlsx") else 1)
    return df


def _read_json(text: str) -> pd.DataFrame:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        try:  # JSON Lines
            return pd.read_json(io.StringIO(text), lines=True, dtype=False)
        except ValueError as exc:
            raise ImportError_("JSON inválido. Envie uma lista de registros ou JSON Lines.") from exc
    if isinstance(data, dict):
        lists = [v for v in data.values() if isinstance(v, list)]
        if not lists and not any(isinstance(v, dict) for v in data.values()):
            return pd.DataFrame([data], dtype=object)  # um único registro
        if len(lists) != 1:
            raise ImportError_("O JSON deve ser uma lista de registros ou um objeto com uma única lista (ex.: {\"data\": [...]}).")
        data = lists[0]
    if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
        raise ImportError_("O JSON deve conter uma lista de objetos (um por linha de dados).")
    return pd.DataFrame(data, dtype=object)


# --------------------------------------------------------------------------- #
# Colunas
# --------------------------------------------------------------------------- #

_SYNONYM_INDEX = {syn: target for target, syns in COLUMN_SYNONYMS.items() for syn in syns}


def map_columns(columns: list[str], report: ImportReport) -> dict[str, str]:
    """Mapeia colunas de origem -> nome padronizado. Exato > sinônimo > aproximado."""
    mapping: dict[str, str] = {}
    used: set[str] = set()
    pending = []
    for col in columns:
        if col == "__row":
            continue
        key = normalize_token(col)
        target = _SYNONYM_INDEX.get(key)
        if target and target not in used:
            method = "exato" if key == target else "sinônimo"
            mapping[col] = target
            used.add(target)
            report.columns_identified.append({"source": str(col), "target": target, "method": method})
        else:
            pending.append((col, key))

    for col, key in pending:
        candidates = difflib.get_close_matches(key, _SYNONYM_INDEX.keys(), n=1, cutoff=0.86)
        target = _SYNONYM_INDEX[candidates[0]] if candidates else None
        if target and target not in used:
            mapping[col] = target
            used.add(target)
            report.columns_identified.append({"source": str(col), "target": target, "method": "aproximado"})
            report.warnings.append(f"A coluna '{col}' foi associada a '{target}' por semelhança de nome. Confira se está correto.")
        else:
            report.columns_ignored.append(str(col))

    report.derived_recalculated = [t for t in DERIVED if t in used]
    for item in report.columns_identified:
        if item["target"] in DERIVED:
            item["method"] += " (ignorada: recalculada)"
    report.missing_required = [c for c in REQUIRED if c not in used]
    report.missing_optional = [c for c in (*DIMENSIONS, "impressions", "clicks", "conversions", "revenue")
                               if c not in used]
    return mapping


# --------------------------------------------------------------------------- #
# Números
# --------------------------------------------------------------------------- #

_NUM_ALLOWED = re.compile(r"[+-]?[\d.,]*\d[\d.,]*([eE][+-]?\d+)?")
_GROUPED_DOT = re.compile(r"^-?\d{1,3}(\.\d{3})+$")
_GROUPED_COMMA = re.compile(r"^-?\d{1,3}(,\d{3})+$")


def _clean_numeric_text(v: str) -> str | None:
    """Remove moeda, espaços e %; devolve None se sobrar algo que não é número."""
    s = str(v).strip()
    s = re.sub(r"(?i)(r\$|us\$|usd|brl|eur|gbp|[$€£%\s\u00a0])", "", s)
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    if not s or not _NUM_ALLOWED.fullmatch(s):
        return None
    return f"-{s}" if neg and not s.startswith("-") else s


def detect_decimal_mark(frames: list[pd.Series], separator: str | None) -> str:
    """Decide ',' ou '.' como decimal usando evidência inequívoca de todas as colunas numéricas."""
    votes = {",": 0, ".": 0}
    for s in frames:
        for v in s.dropna().astype(str).head(5000):
            t = _clean_numeric_text(v)
            if t is None:
                continue
            if "," in t and "." in t:
                votes["," if t.rfind(",") > t.rfind(".") else "."] += 1
            elif "," in t and not _GROUPED_COMMA.match(t):
                votes[","] += 1          # ex.: 12,5  -> decimal vírgula
            elif "." in t and not _GROUPED_DOT.match(t):
                votes["."] += 1          # ex.: 12.5  -> decimal ponto
    if votes[","] != votes["."]:
        return "," if votes[","] > votes["."] else "."
    return "," if separator == "ponto e vírgula" else "."  # empate: convenção do separador


def parse_number(v, decimal_mark: str):
    """Converte um valor para float respeitando o separador decimal. Retorna NaN se ausente/inválido."""
    if _is_missing(v):
        return np.nan
    if isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool):
        return float(v)
    t = _clean_numeric_text(v)
    if t is None:
        return INVALID
    thousands = "." if decimal_mark == "," else ","
    t = t.replace(thousands, "")
    if decimal_mark == ",":
        t = t.replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return INVALID


# --------------------------------------------------------------------------- #
# Datas, plataformas e moeda
# --------------------------------------------------------------------------- #

def parse_dates(series: pd.Series, report: ImportReport) -> pd.Series:
    if pd.api.types.is_datetime64_any_dtype(series):
        report.date_order = "nativo"
        return pd.to_datetime(series, errors="coerce").dt.normalize()

    s = series.map(lambda v: np.nan if _is_missing(v) else v)
    native = s.map(lambda v: isinstance(v, (pd.Timestamp, np.datetime64)) or hasattr(v, "year"))
    text = s.where(~native).astype("string").str.strip()

    iso_mask = text.str.match(r"^\d{4}-\d{1,2}-\d{1,2}", na=False)
    slash = text.str.extract(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})")
    first, second = pd.to_numeric(slash[0], errors="coerce"), pd.to_numeric(slash[1], errors="coerce")
    if (second > 12).any() and not (first > 12).any():
        dayfirst, report.date_order = False, "mês/dia/ano"
    else:
        dayfirst, report.date_order = True, "dia/mês/ano"
        if not (first > 12).any() and slash[0].notna().any():
            report.warnings.append("Datas no formato dd/mm vs mm/dd são ambíguas neste arquivo; foi usado dia/mês/ano.")
    if iso_mask.all() and text.notna().any():
        report.date_order = "ISO (ano-mês-dia)"

    out = pd.Series(pd.NaT, index=s.index, dtype="datetime64[ns]")
    out[iso_mask] = pd.to_datetime(text[iso_mask].str.slice(0, 10), format="mixed", errors="coerce")
    other = ~iso_mask & text.notna()
    out[other] = pd.to_datetime(text[other], dayfirst=dayfirst, format="mixed", errors="coerce")
    out[native] = pd.to_datetime(s[native], errors="coerce")
    return out.dt.normalize()


_DEFAULT_RESOLVER = Resolver()


def normalize_platform(value, resolver: Resolver | None = None) -> str | None:
    if _is_missing(value):
        return None
    return (resolver or _DEFAULT_RESOLVER)(value)


def normalize_currency(value) -> str | None:
    if _is_missing(value):
        return None
    t = str(value).strip()
    return CURRENCY_ALIASES.get(t.lower(), t.upper() if re.fullmatch(r"[A-Za-z]{3}", t) else None)


def _clean_text(v) -> str:
    if _is_missing(v):
        return NOT_INFORMED
    return re.sub(r"\s+", " ", str(v)).strip()[:120]


# --------------------------------------------------------------------------- #
# Métricas derivadas
# --------------------------------------------------------------------------- #

def recalculate_derived(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["ctr"] = safe_div(df["clicks"], df["impressions"], 100.0)
    df["cpc"] = safe_div(df["ad_spend"], df["clicks"])
    df["cpa"] = safe_div(df["ad_spend"], df["conversions"])
    df["roas"] = safe_div(df["revenue"], df["ad_spend"])
    return df


# --------------------------------------------------------------------------- #
# Pipeline principal
# --------------------------------------------------------------------------- #

def _add_drop(reasons: dict, reason: str, rows) -> None:
    rows = list(rows)
    if not rows:
        return
    entry = reasons.setdefault(reason, [])
    entry.extend(int(r) for r in rows)


def process_file(raw: bytes, filename: str, currency_override: str | None = None,
                 resolver: Resolver | None = None, ignore_platforms: set[str] | None = None,
                 default_currency: str = DEFAULT_CURRENCY) -> tuple[pd.DataFrame, ImportReport]:
    """Executa o pipeline completo. Nunca lança exceção: falhas vão para report.errors."""
    report = ImportReport(filename=filename, file_size=len(raw or b""))
    empty = pd.DataFrame(columns=["date", "platform", *DIMENSIONS, "campaign_name", *METRICS, *DERIVED, "source_row"])
    try:
        df_raw = read_raw(raw, filename, report)
        report.rows_total = len(df_raw)
        mapping = map_columns(list(df_raw.columns), report)
        if report.missing_required:
            names = {"date": "data", "platform": "plataforma", "ad_spend": "investimento"}
            raise ImportError_("Colunas obrigatórias ausentes: "
                               + ", ".join(f"{c} ({names[c]})" for c in report.missing_required) + ".")
        df = _standardize(df_raw, mapping, report, currency_override, resolver, ignore_platforms, default_currency)
    except ImportError_ as exc:
        report.errors.append(str(exc))
        report.status = "failed"
        report.rows_dropped = report.rows_total
        return empty, report

    report.rows_imported = len(df)
    report.rows_dropped = report.rows_total - len(df)
    if report.rows_imported == 0:
        report.status = "failed"
        report.errors.append("Nenhuma linha válida após a validação.")
        return empty, report
    report.status = "success" if report.rows_dropped == 0 else "partial"
    report.period_start = df["date"].min().date().isoformat()
    report.period_end = df["date"].max().date().isoformat()
    report.platforms = {k: int(v) for k, v in df["platform"].value_counts().items()}
    report.preview = _preview(df)
    return df, report


PREVIEW_ROWS = 8


def _preview(df: pd.DataFrame) -> list[dict]:
    cols = ["date", "platform", "campaign_type", "industry", "country", "impressions", "clicks",
            "ad_spend", "conversions", "revenue"]
    out = []
    for r in df.sort_values("source_row").head(PREVIEW_ROWS)[cols + ["source_row"]].itertuples(index=False):
        row = r._asdict()
        row["date"] = row["date"].date().isoformat()
        out.append({k: (None if isinstance(v, float) and np.isnan(v) else v) for k, v in row.items()})
    return out


def _standardize(df_raw: pd.DataFrame, mapping: dict, report: ImportReport,
                 currency_override: str | None, resolver: Resolver | None = None,
                 ignore_platforms: set[str] | None = None, default_currency: str = DEFAULT_CURRENCY) -> pd.DataFrame:
    src = df_raw.rename(columns=mapping)
    reasons: dict[str, list[int]] = {}
    rows = src["__row"]

    # 1) Números: decimal decidido com base no arquivo inteiro.
    numeric_present = [c for c in NUMERIC if c in src.columns]
    if report.decimal_mark is None:
        report.decimal_mark = detect_decimal_mark([src[c] for c in numeric_present], report.separator)
        mark = report.decimal_mark
    else:
        mark = "."  # xlsx: números nativos; textos seguem padrão internacional...
        text_vals = [src[c][src[c].map(lambda v: isinstance(v, str))] for c in numeric_present]
        if any(len(t) for t in text_vals):
            mark = detect_decimal_mark(text_vals, None)

    out = pd.DataFrame(index=src.index)
    invalid_number = pd.Series(False, index=src.index)
    for col in NUMERIC:
        if col not in src.columns:
            out[col] = np.nan
            continue
        parsed = src[col].map(lambda v: parse_number(v, mark)).astype(object)
        bad = parsed.map(lambda x: isinstance(x, str) and x == INVALID).astype(bool)
        invalid_number |= bad
        out[col] = pd.to_numeric(parsed.where(~bad, np.nan), errors="coerce").astype("float64")
    _add_drop(reasons, "valor numérico inválido", rows[invalid_number])

    # 2) Datas
    out["date"] = parse_dates(src["date"], report)
    _add_drop(reasons, "data ausente ou inválida", rows[out["date"].isna() & ~invalid_number])

    # 3) Plataforma
    out["platform"] = src["platform"].map(lambda v: normalize_platform(v, resolver))
    unknown = out["platform"].isna()
    raw_unknown = src.loc[unknown & ~invalid_number & out["date"].notna(), "platform"]
    raw_unknown = raw_unknown[~raw_unknown.map(_is_missing)].map(lambda v: str(v).strip())
    ignored = set(ignore_platforms or ())
    is_ignored = src["platform"].map(lambda v: not _is_missing(v) and str(v).strip() in ignored)
    _add_drop(reasons, "plataforma ignorada na importação", rows[unknown & is_ignored & ~invalid_number & out["date"].notna()])
    _add_drop(reasons, "plataforma ausente ou não reconhecida",
              rows[unknown & ~is_ignored & ~invalid_number & out["date"].notna()])
    counts = raw_unknown[~raw_unknown.isin(ignored)].value_counts()
    report.unknown_platforms = [{"value": str(v), "rows": int(n)} for v, n in counts.head(50).items()]
    if report.unknown_platforms:
        report.warnings.append("Plataformas não reconhecidas (linhas não importadas): "
                               + ", ".join(u["value"] for u in report.unknown_platforms[:10]) + ".")

    # 4) Dimensões e texto opcional
    for col in DIMENSIONS:
        out[col] = src[col].map(_clean_text) if col in src.columns else NOT_INFORMED
    out["campaign_name"] = src["campaign_name"].map(
        lambda v: None if _is_missing(v) else _clean_text(v)) if "campaign_name" in src.columns else None
    out["product"] = src["product"].map(
        lambda v: None if _is_missing(v) else _clean_text(v)) if "product" in src.columns else None
    out["source_row"] = rows

    valid = ~invalid_number & out["date"].notna() & out["platform"].notna()

    # 5) Regras de negócio
    no_spend = out["ad_spend"].isna() & valid
    _add_drop(reasons, "investimento (ad_spend) ausente", rows[no_spend])
    valid &= ~no_spend

    negative = (out[list(NUMERIC)] < 0).any(axis=1) & valid
    _add_drop(reasons, "valor negativo", rows[negative])
    valid &= ~negative

    click_gt_impr = (out["clicks"] > out["impressions"]) & valid
    _add_drop(reasons, "cliques maiores que impressões", rows[click_gt_impr])
    valid &= ~click_gt_impr

    for col in INTEGER_METRICS:
        frac = (out[col].notna() & (out[col] % 1 != 0)) & valid
        if frac.any():
            report.warnings.append(f"{int(frac.sum())} valor(es) fracionário(s) em '{col}' foram arredondados.")
            out.loc[frac, col] = out.loc[frac, col].round()

    conv_gt_clicks = (out["conversions"] > out["clicks"]) & valid
    if conv_gt_clicks.any():
        report.warnings.append(f"{int(conv_gt_clicks.sum())} linha(s) com mais conversões que cliques "
                               "(possível conversão pós-visualização). Mantidas.")

    # 6) Moeda: por linha (um arquivo pode misturar moedas; a conversão usa as cotações do workspace)
    report.currency, report.currency_assumed = _resolve_currency(src, out, valid, rows, reasons, report, currency_override, default_currency)
    if "currency" in src.columns and not currency_override:
        codes = src["currency"].map(normalize_currency)
        out["currency"] = codes.where(codes.notna(), report.currency)
    else:
        out["currency"] = report.currency

    # 7) Duplicatas exatas
    key_cols = ["date", "platform", *DIMENSIONS, "campaign_name", *METRICS]
    dup = out[key_cols].duplicated(keep="first") & valid
    _add_drop(reasons, "linha duplicada", rows[dup])
    valid &= ~dup

    report.drop_reasons = sorted(
        ({"reason": r, "count": len(v), "rows": sorted(v)[:20]} for r, v in reasons.items()),
        key=lambda d: -d["count"])

    for col in ("impressions", "clicks", "conversions", "revenue"):
        if col in report.missing_optional:
            report.warnings.append(f"Coluna '{col}' ausente: as métricas que dependem dela ficarão sem valor (não zero).")

    result = out[valid].copy()
    result = recalculate_derived(result)
    ordered = ["date", "platform", *DIMENSIONS, "campaign_name", "product", *METRICS, *FINANCE, *DERIVED,
               "currency", "source_row"]
    return result[ordered].sort_values(["date", "platform"]).reset_index(drop=True)


def _resolve_currency(src, out, valid, rows, reasons, report, override, default):
    if override:
        code = normalize_currency(override)
        if not code:
            raise ImportError_(f"Moeda inválida: {override}. Use um código de 3 letras, como BRL ou USD.")
        if "currency" in src.columns:
            report.warnings.append("A moeda escolhida no envio substituiu a coluna de moeda do arquivo.")
        return code, False
    if "currency" not in src.columns:
        report.warnings.append(f"O arquivo não informa a moeda. Valores tratados como {default} (provisório).")
        return default, True
    codes = src["currency"].map(normalize_currency)
    counts = codes[valid].value_counts()
    if counts.empty:
        report.warnings.append(f"Coluna de moeda sem valores válidos. Valores tratados como {default} (provisório).")
        return default, True
    main = counts.index[0]
    report.currencies = {str(k): int(v) for k, v in counts.items()}
    if len(counts) > 1:
        report.warnings.append(f"O arquivo mistura moedas ({', '.join(counts.index)}). Todas as linhas foram importadas "
                               "com a própria moeda; cadastre as cotações em Workspaces para somá-las na moeda principal.")
    return main, False
