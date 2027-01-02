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

# Nome de cada campo nas mensagens do relatório (o nome interno nunca aparece para quem importa).
FIELD_LABELS = {"date": "data", "platform": "plataforma", "campaign_type": "tipo de campanha", "industry": "setor",
                "country": "país", "campaign_name": "campanha", "product": "produto", "currency": "moeda",
                "impressions": "impressões", "clicks": "cliques", "ad_spend": "investimento",
                "conversions": "conversões", "revenue": "receita", "cogs": "custo dos produtos",
                "other_costs": "outros custos", "new_customers": "novos clientes"}
REQUIRED_EXAMPLES = {"date": '"Data", "Dia" ou "Day"', "ad_spend": '"Investimento", "Custo" ou "Amount spent"'}

# Sinônimos já normalizados (ver _column_key: minúsculas, sem acento, separador "_", "/" vira "por").
# A ordem importa: quando duas colunas do arquivo servem para o mesmo campo, vale a que vem antes na lista.
COLUMN_SYNONYMS: dict[str, list[str]] = {
    "date": ["date", "data", "dia", "day", "data_do_relatorio", "report_date", "reporting_date",
             "data_da_campanha", "by_day", "por_dia", "gregorian_date", "data_gregoriana", "periodo", "period",
             # início do período: só quando não há coluna de dia
             "date_start", "data_inicio", "start_date", "data_de_inicio", "reporting_starts",
             "inicio_dos_relatorios", "desde"],
    "platform": ["platform", "plataforma", "canal", "channel", "rede", "network", "ad_platform",
                 "midia", "media", "source", "fonte", "publisher_platform"],
    "campaign_type": ["campaign_type", "tipo_de_campanha", "tipo_campanha", "tipo", "type",
                      "campaign_objective", "objetivo", "objective", "formato", "format",
                      "advertising_channel_type"],
    "industry": ["industry", "setor", "segmento", "segment", "vertical", "nicho", "ramo",
                 "industria", "sector"],
    "country": ["country", "pais", "country_name", "pais_de_veiculacao", "regiao", "region",
                "location", "localizacao", "geo"],
    "campaign_name": ["campaign_name", "campaign", "campanha", "nome_da_campanha", "nome_campanha", "ad_campaign",
                      "campaign_id", "id_da_campanha", "nome_do_anuncio", "ad_name"],
    "impressions": ["impressions", "impressoes", "impr", "imps", "impressoes_totais", "views_impressions"],
    "clicks": ["clicks", "cliques", "clique", "click", "link_clicks", "cliques_no_link", "clicks_destination",
               "cliques_destino", "pin_clicks", "clicks_all", "cliques_todos"],
    "ad_spend": ["ad_spend", "spend", "investimento", "gasto", "gastos", "custo", "cost",
                 "valor_gasto", "valor_investido", "amount_spent", "valor_usado", "despesas", "despesa", "expense",
                 "total_spent", "total_gasto", "spend_in_account_currency", "custo_do_anuncio", "custo_dos_anuncios",
                 "gasto_com_anuncios", "investimento_em_anuncios", "investimento_em_midia", "ad_cost", "custo_total",
                 "total_cost", "investimento_total", "verba", "budget_spent"],
    # "Resultados" muda de sentido conforme o objetivo da campanha: compras e pedidos vêm antes.
    "conversions": ["conversions", "conversoes", "conversao", "conv", "total_conversions", "total_de_conversoes",
                    "purchases", "compras", "website_purchases", "compras_no_site", "complete_payment",
                    "pagamento_concluido", "orders", "pedidos", "total_orders", "total_de_pedidos",
                    "7_day_total_orders", "total_de_pedidos_em_7_dias", "vendas_por_product_ads",
                    "vendas_por_publicidade", "results", "resultados", "leads"],
    "revenue": ["revenue", "receita", "faturamento", "conversion_value", "valor_de_conversao",
                "valor_conversao", "conv_value", "valor_conv", "valor_de_conv", "valor_da_conv",
                "total_conversion_value", "valor_total_de_conversao", "purchases_conversion_value",
                "purchase_conversion_value", "website_purchases_conversion_value",
                "valor_de_conversao_da_compra", "valor_de_conversao_de_compra", "valor_de_conversao_de_compras",
                "valor_de_conversao_das_compras", "valor_de_conversao_de_compras_no_site",
                "purchase_value", "total_purchase_value", "valor_da_compra", "valor_das_compras",
                "valor_total_da_compra", "valor_total_de_compras", "valor_total_das_compras",
                "complete_payment_value", "total_complete_payment_value", "gross_revenue", "receita_bruta", "gmv",
                "total_order_value", "valor_dos_pedidos", "valor_em_vendas", "receita_total", "total_revenue",
                "7_day_total_sales", "vendas_totais_em_7_dias", "vendas", "sales"],
    "currency": ["currency", "moeda", "currency_code", "codigo_moeda", "codigo_da_moeda"],
    # Financeiro opcional. "custo" sozinho continua sendo investimento em mídia.
    "cogs": ["cogs", "cmv", "cpv", "custo_produtos", "custo_dos_produtos", "custo_de_produtos", "custo_do_produto",
             "custo_mercadoria", "custo_das_mercadorias", "custo_mercadorias_vendidas", "custo_dos_produtos_vendidos",
             "cost_of_goods", "cost_of_goods_sold", "product_cost"],
    "other_costs": ["other_costs", "outros_custos", "custos_operacionais", "operating_costs", "taxas", "fees",
                    "frete", "shipping_cost", "custos_adicionais"],
    "new_customers": ["new_customers", "novos_clientes", "clientes_novos", "first_time_customers", "primeiras_compras",
                      "new_buyers"],
    "product": ["product", "produto", "sku", "servico", "service", "produto_servico", "item", "product_name",
                "nome_do_produto", "linha_de_produto"],
    # Derivadas: reconhecidas apenas para serem ignoradas (recalculadas).
    "ctr": ["ctr", "taxa_de_cliques", "click_through_rate", "click_thru_rate", "ctr_percent", "ctr_pct"],
    "cpc": ["cpc", "custo_por_clique", "cost_per_click", "cpc_medio", "cpc_med", "avg_cpc", "average_cpc"],
    "cpa": ["cpa", "custo_por_aquisicao", "custo_por_conversao", "cost_per_conversion",
            "cost_per_acquisition", "custo_por_resultado", "cost_per_result", "custo_por_resultados",
            "cost_per_results", "custo_por_conv", "cost_por_conv", "custo_por_compra", "cost_per_purchase",
            "custo_por_pedido"],
    "roas": ["roas", "retorno_sobre_investimento_em_anuncios", "return_on_ad_spend",
             "purchase_roas", "roas_de_compras", "roas_das_compras", "valor_conv_por_custo", "conv_value_por_cost"],
}

# Plataformas: catálogo em services/platforms.py (nativas + as cadastradas em cada workspace).
from machine_learning.common import plural  # noqa: E402
from services.platforms import BUILTIN, BUILTIN_ALIASES as PLATFORM_ALIASES, Resolver  # noqa: E402

SUPPORTED_PLATFORMS = tuple(p.name for p in BUILTIN)

MISSING_TOKENS = {"", "-", "--", "—", "na", "n/a", "nan", "null", "none", "nd", "n.d.", "#n/d", "#n/a"}

CURRENCY_ALIASES = {"r$": "BRL", "brl": "BRL", "real": "BRL", "reais": "BRL",
                    "us$": "USD", "usd": "USD", "$": "USD", "dolar": "USD", "dolares": "USD", "dollar": "USD",
                    "dollars": "USD", "euros": "EUR", "libra": "GBP", "libras": "GBP",
                    "eur": "EUR", "€": "EUR", "euro": "EUR", "gbp": "GBP", "£": "GBP"}
KNOWN_CURRENCIES = ("BRL", "USD", "EUR", "GBP", "ARS", "CLP", "COP", "MXN", "CAD", "AUD", "INR", "AED")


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
    highlights: list[dict] = field(default_factory=list)   # {title, text}: o que não pode passar despercebido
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


NOT_A_TEXT_TABLE = ("O arquivo não parece ser um CSV. Exporte de novo pela plataforma, em CSV ou Excel (.xlsx), "
                    "e envie sem mudar a extensão.")
HEADER_SCAN_ROWS = 25
MAX_SHEETS = 30


def _report_sheets(report: ImportReport, read: str, others: list[str], with_data: list[str]) -> None:
    def names(items):
        return ", ".join(f'"{n}"' for n in items[:10]) + (" e outras" if len(items) > 10 else "")
    if with_data:
        report.highlights.append({
            "title": f'Só a aba "{read}" foi lida.',
            "text": (f"Também parece haver dados em: {names(with_data)}. Se forem dados diferentes, salve cada aba em um "
                     "arquivo e envie um por vez.")})
    elif others:
        report.warnings.append(f'Foi lida a aba "{read}". Ficaram de fora: {names(others)}.')


def _looks_binary(raw: bytes, text: str) -> bool:
    """Planilha, PDF ou imagem renomeados para .csv."""
    if raw.startswith((b"PK\x03\x04", b"\xd0\xcf\x11\xe0", b"%PDF")):
        return True
    head = text[:4000]
    odd = sum(c == "\ufffd" or (ord(c) < 32 and c not in "\t\n\r\f") for c in head)
    return "\x00" in head or odd > len(head) * 0.02


def _head_rows(text: str, sep: str) -> list[tuple[int, list[str]]]:
    """Primeiras linhas do arquivo: (quantas linhas de texto vêm antes, células)."""
    reader = csv.reader(io.StringIO(text, newline=None), delimiter=sep)
    out, before = [], 0
    try:
        for row in reader:
            out.append((before, row))
            before = reader.line_num
            if len(out) >= HEADER_SCAN_ROWS:
                break
    except csv.Error:      # aspas soltas ou campo enorme: a leitura completa explica o problema
        pass
    return out


def _line_numbers(body: io.StringIO, sep: str, before: int) -> list[int]:
    """Linha do arquivo em que começa cada linha de dados. O pandas pula as vazias, e um texto entre aspas pode
    ocupar várias, então contar de uma em uma apontaria para a linha errada."""
    reader = csv.reader(body, delimiter=sep)
    out, line = [], before + 1
    for row in reader:
        if len(row) > 1 or (row and row[0].strip()):
            out.append(line)
        line = before + reader.line_num + 1
    return out[1:]            # a primeira é o cabeçalho


def _find_header(rows: list[list]) -> tuple[int, int]:
    """(posição, colunas reconhecidas) da linha de cabeçalho. Relatórios exportados costumam trazer título e
    período antes da tabela; sem pelo menos duas colunas conhecidas, vale a primeira linha."""
    scores = [len({t for t in (_known_target(c)[0] for c in row) if t}) for row in rows]
    best = max(scores, default=0)
    return (scores.index(best), best) if best >= 2 else (0, best)


def detect_separator(text: str) -> str:
    """Separador que revela um cabeçalho conhecido; sem isso, o mais consistente nas primeiras linhas."""
    lines = [ln for ln in text.splitlines()[:50] if ln.strip()]
    if not lines:
        raise ImportError_("O arquivo está vazio.")
    known = {sep: _find_header([row for _, row in _head_rows(text, sep)])[1] for sep in ("\t", ";", ",", "|")}
    if max(known.values()) >= 2:
        return max(known, key=known.get)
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
    skipped = 0      # linhas antes do cabeçalho
    if not raw:
        raise ImportError_("O arquivo está vazio.")

    if ext == "xlsx":
        _check_xlsx_safety(raw)
        try:
            with pd.ExcelFile(io.BytesIO(raw), engine="openpyxl") as book:
                heads = {name: _find_header(book.parse(name, header=None, nrows=HEADER_SCAN_ROWS, dtype=object)
                                            .values.tolist()) for name in book.sheet_names[:MAX_SHEETS]}
                # A primeira aba com cabeçalho conhecido: a capa não impede a leitura.
                sheet = next((n for n, (_, known) in heads.items() if known >= 2), book.sheet_names[0])
                skipped = heads[sheet][0]
                df = book.parse(sheet, skiprows=skipped, dtype=object)
                _report_sheets(report, sheet, [n for n in book.sheet_names if n != sheet],
                               [n for n, (_, known) in heads.items() if known >= 2 and n != sheet])
        except Exception as exc:  # openpyxl lança vários tipos
            raise ImportError_("Não foi possível ler a planilha. Abra no Excel, salve de novo como .xlsx ou CSV "
                               "e envie outra vez.") from exc
        report.decimal_mark = "da própria planilha"
        df = df.dropna(how="all")
        lines = list(df.index + skipped + 2)
    elif ext == "json":
        text, report.encoding = _decode(raw)
        df = _read_json(text)
    else:
        text, report.encoding = _decode(raw)
        if _looks_binary(raw, text):
            raise ImportError_(NOT_A_TEXT_TABLE)
        sep = "\t" if ext == "tsv" else detect_separator(text)
        report.separator = {"\t": "tabulação", ";": "ponto e vírgula", ",": "vírgula", "|": "barra vertical"}[sep]
        head = _head_rows(text, sep)
        skipped = head[_find_header([row for _, row in head])[0]][0] if head else 0
        body = io.StringIO(text, newline=None)
        for _ in range(skipped):
            body.readline()
        start = body.tell()
        try:
            df = pd.read_csv(body, sep=sep, dtype=str, keep_default_na=False,
                             skip_blank_lines=True, engine="python")
        except Exception as exc:
            raise ImportError_(_text_error(exc, skipped)) from exc
        body.seek(start)
        lines = _line_numbers(body, sep, skipped)
        if len(lines) != len(df):        # linhas malformadas que o pandas junta: fica a contagem simples
            lines = list(range(skipped + 2, skipped + 2 + len(df)))

    if df.empty or len(df.columns) == 0:
        raise ImportError_("O arquivo não contém linhas de dados.")
    if len(df) > MAX_ROWS:
        raise ImportError_(f"O arquivo tem {len(df):,} linhas; o limite por importação é {MAX_ROWS:,}.")
    # Linha no arquivo original (cabeçalho = linha 1) para o relatório.
    df = df.reset_index(drop=True)
    df["__row"] = np.arange(1, len(df) + 1) if ext == "json" else lines
    if skipped:
        report.warnings.append(f"As colunas começam na linha {skipped + 1}; o que vinha antes (título e período) "
                               "não entrou na conta.")
    return df


def _text_error(exc: Exception, skipped: int) -> str:
    m = re.search(r"Expected (\d+) fields in line (\d+), saw (\d+)", str(exc))
    if not m:
        return NOT_A_TEXT_TABLE
    return (f"A linha {int(m[2]) + skipped} tem {m[3]} colunas e o cabeçalho tem {m[1]}. Corrija essa linha "
            "(costuma ser uma vírgula fora do lugar) ou exporte o arquivo de novo pela plataforma.")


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
_SYNONYM_ORDER = {syn: n for syns in COLUMN_SYNONYMS.values() for n, syn in enumerate(syns)}
_TITLE_CURRENCY = re.compile(r"[(\[]\s*([A-Za-z]{3}|[Uu][Ss]\$|[Rr]\$|[$€£])\s*[)\]]")
_CELL_CURRENCY = re.compile(r"(?<![A-Za-z])(US\$|R\$|€|£)", re.IGNORECASE)
_PER_UNIT = re.compile(r"\s*/\s*(?=(conv|custo|cost|cli|compra|purchase|result|pedido|order))", re.IGNORECASE)
# Médias, taxas e valores por unidade nunca são investimento, receita ou contagem.
_RATE_WORDS = re.compile(r"(^|_)(por|per|avg|average|medio|media|med|taxa|rate)(_|$)")

# "Network (with search partners)" e "Rede (com parceiros de pesquisa)" dividem o Google por rede; não dizem qual é a
# plataforma do arquivo.
_SEARCH_PARTNERS = re.compile(r"^(network|rede)_.*(partner|parceir)")


def _split_currency(col) -> tuple[str, str | None]:
    """'Valor usado (BRL)' -> ('Valor usado', 'BRL'). '($)' sai do nome, mas não diz qual é o dólar ou peso."""
    found: list[str] = []

    def take(m):
        code = CURRENCY_ALIASES.get(m[1].lower()) or m[1].upper()
        if code not in KNOWN_CURRENCIES:
            return m[0]                       # "(CTR)", "(UTC)", "(all)": não é moeda
        if m[1] != "$":
            found.append(code)
        return " "
    return _TITLE_CURRENCY.sub(take, str(col)), found[0] if found else None


def _column_key(name: str) -> str:
    return normalize_token(_PER_UNIT.sub(" por ", name))    # "Valor / conv." não é "Valor conv."


def _column_keys(col) -> tuple[str, str]:
    """Nome normalizado sem a moeda e, em segundo lugar, também sem as explicações entre parênteses."""
    name = _split_currency(col)[0]
    return _column_key(name), _column_key(re.sub(r"\([^)]*\)", " ", name))


def _known_target(col) -> tuple[str | None, tuple]:
    """(campo, prioridade) pelo dicionário de sinônimos. Menor prioridade vence."""
    full, short = _column_keys(col)
    if full in _SYNONYM_INDEX:
        return _SYNONYM_INDEX[full], (0, _SYNONYM_ORDER[full])
    target = _SYNONYM_INDEX.get(short)
    if target and target != "platform":      # "Plataforma (origem)" só entra por semelhança, com aviso
        return target, (1, _SYNONYM_ORDER[short])
    return None, ()


def _similar_target(col) -> str | None:
    if _SEARCH_PARTNERS.search(_column_keys(col)[0]):
        return None
    for key in dict.fromkeys(_column_keys(col)):
        for close in difflib.get_close_matches(key, _SYNONYM_INDEX.keys(), n=1, cutoff=0.86):
            target = _SYNONYM_INDEX[close]
            if target not in NUMERIC or not _RATE_WORDS.search(key):
                return target
    return None


def map_columns(columns: list[str], report: ImportReport) -> dict[str, str]:
    """Mapeia colunas de origem -> nome padronizado. Exato > sinônimo > aproximado."""
    columns = [c for c in columns if c != "__row"]
    known = {col: _known_target(col) for col in columns}
    best: dict[str, str] = {}                 # campo -> coluna; no empate vale a ordem do arquivo
    for col, (target, rank) in known.items():
        if target and (target not in best or rank < known[best[target]][1]):
            best[target] = col
    mapping: dict[str, str] = {}
    used = set(best)
    pending = []
    for col in columns:
        target = known[col][0]
        if target and best[target] == col:
            method = "exato" if normalize_token(col) == target else "sinônimo"
            mapping[col] = target
            report.columns_identified.append({"source": str(col), "target": target, "method": method})
        else:
            pending.append(col)

    for col in pending:
        target = known[col][0] or _similar_target(col)
        if known[col][0] in ("ad_spend", "revenue", "conversions"):
            report.warnings.append(f'"{col}" e "{best[target]}" servem para {FIELD_LABELS[target]}; '
                                   f'foi usada a coluna "{best[target]}".')
        if target and target not in used:
            mapping[col] = target
            used.add(target)
            report.columns_identified.append({"source": str(col), "target": target, "method": "aproximado"})
            if target not in DERIVED:
                report.warnings.append(f'A coluna "{col}" foi lida como {FIELD_LABELS[target]} por semelhança de nome. '
                                       "Confira se está certo.")
        elif target not in DERIVED:           # outra versão de CTR, CPC... também é só recalculada
            report.columns_ignored.append(str(col))
            if _SEARCH_PARTNERS.search(_column_keys(col)[0]):
                report.warnings.append(f'A coluna "{col}" divide os resultados dentro do Google e não diz qual é a '
                                       "plataforma do arquivo. Ela não foi usada.")

    report.derived_recalculated = [t for t in DERIVED if t in used]
    for item in report.columns_identified:
        if item["target"] in DERIVED:
            item["method"] = "não usada: o AdHub recalcula"
    report.missing_required = [c for c in REQUIRED if c not in used]
    report.missing_optional = [c for c in (*DIMENSIONS, "impressions", "clicks", "conversions", "revenue")
                               if c not in used]
    return mapping


# --------------------------------------------------------------------------- #
# Números
# --------------------------------------------------------------------------- #

_NUM_ALLOWED = re.compile(r"[+-]?[\d.,]*\d[\d.,]*([eE][+-]?\d+)?")
_GROUPED_DOT = re.compile(r"^[+-]?[1-9]\d{0,2}(\.\d{3})+$")
_GROUPED_COMMA = re.compile(r"^[+-]?[1-9]\d{0,2}(,\d{3})+$")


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


def _decimal_of(t: str, decimal_mark: str) -> str | None:
    """Separador decimal deste número. Vale o do arquivo, a não ser que o próprio número mostre o contrário:
    "200.10" num arquivo com vírgula não pode ser milhar. None: não dá para saber."""
    other = "." if decimal_mark == "," else ","
    if other not in t:
        return decimal_mark
    if decimal_mark in t:
        return max((".", ","), key=t.rfind)
    if (_GROUPED_DOT if other == "." else _GROUPED_COMMA).match(t):
        return decimal_mark
    return other if t.count(other) == 1 else None


def parse_number(v, decimal_mark: str):
    """Converte um valor para float respeitando o separador decimal. Retorna NaN se ausente/inválido."""
    if _is_missing(v):
        return np.nan
    if isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool):
        return float(v)
    t = _clean_numeric_text(v)
    if t is None:
        return INVALID
    decimal_mark = _decimal_of(t, decimal_mark)
    if decimal_mark is None:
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

OLDEST_DATE = pd.Timestamp("2000-01-01")
MONTHS = ("janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
          "novembro", "dezembro")


def _to_datetime(values: pd.Series, **kw) -> pd.Series:
    """Datas que não cabem no calendário do pandas (ano 0205, por exemplo) viram ausentes, sem derrubar o arquivo."""
    out = pd.to_datetime(values, errors="coerce", **kw)
    return out.where(out.dt.year.between(1700, 2250)).astype("datetime64[ns]")


def _spelled_out(text: pd.Series) -> pd.Series:
    """"2 de janeiro de 2025" e "1 de jan. de 2025" -> "2025-1-2". O pandas só conhece os meses em inglês."""
    parts = text.str.extract(r"^(\d{1,2})º?(?:\s+de\s+|[\s/-]+)([^\W\d_]{3,9})\.?(?:\s+de\s+|[\s/-]+)((?:20)?\d{2})$")

    def number(name):
        token = normalize_token(name)
        return next((n for n, full in enumerate(MONTHS, 1) if len(token) > 2 and full.startswith(token)), None)
    month = parts[1].map(number, na_action="ignore")
    return "20" + parts[2].str[-2:] + "-" + month.astype("Int64").astype("string") + "-" + parts[0]


def _today() -> pd.Timestamp:
    return pd.Timestamp.now().normalize()


def parse_dates(series: pd.Series, report: ImportReport) -> pd.Series:
    if pd.api.types.is_datetime64_any_dtype(series):
        report.date_order = "da própria planilha"
        return _to_datetime(series).dt.normalize()

    s = series.map(lambda v: np.nan if _is_missing(v) else v)
    native = s.map(lambda v: isinstance(v, (pd.Timestamp, np.datetime64)) or hasattr(v, "year"))
    text = s.where(~native).astype("string").str.strip()

    # Ano na frente ou mês por extenso não têm ambiguidade: 2025-01-05, 2025/01/05, 2025.01.05, 20250105, 5 de jan. de 2025
    iso = text.str.extract(r"^(\d{4})([-/.])(\d{1,2})\2(\d{1,2})(?!\d)")
    compact = text.str.extract(r"^((?:19|20)\d{2})(\d{2})(\d{2})$")
    iso = (iso[0] + "-" + iso[2] + "-" + iso[3]).fillna(compact[0] + "-" + compact[1] + "-" + compact[2])
    year_first = iso.notna().all()
    iso = iso.fillna(_spelled_out(text.where(iso.isna())))
    iso_mask = iso.notna()
    slash = text.str.extract(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})")
    first, second = pd.to_numeric(slash[0], errors="coerce"), pd.to_numeric(slash[1], errors="coerce")
    if (second > 12).sum() > (first > 12).sum():
        dayfirst, report.date_order = False, "mês/dia/ano"
    else:
        dayfirst, report.date_order = True, "dia/mês/ano"
        if not (first > 12).any() and slash[0].notna().any():
            report.warnings.append("Datas no formato dd/mm vs mm/dd são ambíguas neste arquivo; foi usado dia/mês/ano.")
    if year_first and text.notna().any():
        report.date_order = "ano-mês-dia"

    out = pd.Series(pd.NaT, index=s.index, dtype="datetime64[ns]")
    out[iso_mask] = _to_datetime(iso[iso_mask], format="%Y-%m-%d")
    other = ~iso_mask & text.notna()
    out[other] = _to_datetime(text[other], dayfirst=dayfirst, format="mixed")
    # O pandas inverte dia e mês por conta própria quando o mês passa de 12: 01/15/2025 entraria calado como 15/01.
    other_order = (second if dayfirst else first) > 12
    if other_order.any():
        out[other_order] = pd.NaT
        report.warnings.append(f"As datas foram lidas como {report.date_order}. Nesse formato, "
                               + plural(int(other_order.sum()), "linha tem um mês que não existe e ficou", "linhas têm um mês que não existe e ficaram")
                               + " de fora. Deixe todas no mesmo formato.")
    out[native] = _to_datetime(s[native])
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
    plain = unicodedata.normalize("NFD", t.lower())
    plain = "".join(c for c in plain if not unicodedata.combining(c))     # "Dólar" é "dolar"
    return CURRENCY_ALIASES.get(plain, t.upper() if re.fullmatch(r"[A-Za-z]{3}", t) else None)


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
                 default_currency: str = DEFAULT_CURRENCY,
                 file_platform: str | None = None) -> tuple[pd.DataFrame, ImportReport]:
    """Executa o pipeline completo. Nunca lança exceção: falhas vão para report.errors.

    file_platform: plataforma de todas as linhas, para relatórios que não trazem essa coluna."""
    report = ImportReport(filename=filename, file_size=len(raw or b""))
    empty = pd.DataFrame(columns=["date", "platform", *DIMENSIONS, "campaign_name", *METRICS, *DERIVED, "source_row"])
    try:
        df_raw = read_raw(raw, filename, report)
        report.rows_total = len(df_raw)
        mapping = map_columns(list(df_raw.columns), report)
        if file_platform and "platform" in report.missing_required:
            df_raw["platform"] = file_platform
            report.missing_required.remove("platform")
        elif file_platform:
            report.warnings.append("O arquivo já traz a plataforma de cada linha; a escolha feita no envio não foi usada.")
        if report.missing_required:
            raise ImportError_(_missing_required_text(report.missing_required))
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


def _missing_required_text(missing: list[str]) -> str:
    absent = [c for c in missing if c != "platform"]
    if not absent:
        return ("O arquivo não diz de qual plataforma ele é. Escolha a plataforma no envio ou acrescente "
                'uma coluna "Plataforma".')
    text = ("Falta a coluna obrigatória de " if len(absent) == 1 else "Faltam as colunas obrigatórias de ") + " e de ".join(
        f"{FIELD_LABELS[c]} (por exemplo, {REQUIRED_EXAMPLES[c]})" for c in absent)
    text += ". Inclua no relatório da plataforma, exporte e envie de novo."
    return text + (" A plataforma pode ser escolhida no envio." if "platform" in missing else "")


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
    swapped = pd.Series(False, index=src.index)      # número com o outro separador decimal
    other_mark = "." if mark == "," else ","
    for col in NUMERIC:
        if col not in src.columns:
            out[col] = np.nan
            continue
        parsed = src[col].map(lambda v: parse_number(v, mark)).astype(object)
        bad = parsed.map(lambda x: isinstance(x, str) and x == INVALID).astype(bool)
        invalid_number |= bad
        suspects = src[col][src[col].map(lambda v: isinstance(v, str) and other_mark in v) & ~bad]
        swapped[suspects.index[suspects.map(
            lambda v: not _is_missing(v) and _decimal_of(_clean_numeric_text(v), mark) == other_mark).astype(bool)]] = True
        out[col] = pd.to_numeric(parsed.where(~bad, np.nan), errors="coerce").astype("float64")

    # 2) Datas. Linhas de total e rodapé saem antes de qualquer contagem.
    out["date"] = parse_dates(src["date"], report)
    summary = _summary_rows(src, out, report)
    if summary.any():
        found = [str(int(r)) for r in rows[summary]]
        report.rows_total -= len(found)
        report.warnings.append(("A linha " + found[0] + " é de total ou rodapé e não entrou na conta.") if len(found) == 1
                               else ("As linhas " + ", ".join(found[:10]) + (" e outras" if len(found) > 10 else "") + " são de total ou rodapé e não entraram na conta."))
        src, out, invalid_number, rows = src[~summary], out[~summary].copy(), invalid_number[~summary], rows[~summary]
        swapped = swapped[~summary]
    if swapped.any():
        lines = [str(int(r)) for r in rows[swapped]]
        names = {",": "vírgula", ".": "ponto"}
        report.warnings.append(
            f"O arquivo mistura vírgula e ponto nos decimais. A maioria usa {names[mark]}; nestas linhas o sinal "
            f"de {names[other_mark]} foi lido como decimal: {', '.join(lines[:10])}{' e outras' if len(lines) > 10 else ''}. "
            "Confira os valores.")
    _add_drop(reasons, "valor numérico inválido", rows[invalid_number])
    _add_drop(reasons, "data ausente ou inválida", rows[out["date"].isna() & ~invalid_number])
    # Um ano digitado errado deslocaria "últimos 30 dias" e todos os períodos, que partem da última data.
    today = _today()
    off = (out["date"] < OLDEST_DATE) | (out["date"] > today + pd.Timedelta(days=366))
    _add_drop(reasons, "data fora da faixa aceita (do ano 2000 até um ano à frente de hoje)", rows[off & ~invalid_number])
    out.loc[off, "date"] = pd.NaT
    future = out["date"] > today + pd.Timedelta(days=1)      # o fuso do servidor pode estar um dia atrás
    if future.any():
        report.highlights.append({
            "title": "Há datas no futuro.",
            "text": (f"{int(future.sum())} linhas têm data depois de hoje, até {out['date'].max():%d/%m/%Y}. Elas foram "
                     "importadas, mas mudam os períodos das telas, que contam a partir da última data. Confira o ano.")})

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
    _add_drop(reasons, "investimento ausente", rows[no_spend])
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
            report.warnings.append(plural(int(frac.sum()), f"valor com casas decimais em {FIELD_LABELS[col]} foi arredondado.",
                                          f"valores com casas decimais em {FIELD_LABELS[col]} foram arredondados."))
            out.loc[frac, col] = out.loc[frac, col].round()

    conv_gt_clicks = (out["conversions"] > out["clicks"]) & valid
    if conv_gt_clicks.any():
        report.warnings.append(plural(int(conv_gt_clicks.sum()), "linha", "linhas") + " com mais conversões que cliques "
                               "(possível conversão pós-visualização). Nada foi descartado.")

    # 6) Moeda: por linha (um arquivo pode misturar moedas; a conversão usa as cotações do workspace)
    report.currency, report.currency_assumed = _resolve_currency(
        src, valid, report, currency_override, default_currency, _title_currency(mapping))
    if "currency" in src.columns and not currency_override:
        codes = src["currency"].map(normalize_currency)
        out["currency"] = codes.where(codes.notna(), report.currency)
        unclear = codes.isna() & valid
        if unclear.any() and codes[valid].notna().any():
            read = src.loc[unclear, "currency"]
            read = [f'"{v}"' for v in read[~read.map(_is_missing)].astype(str).str.strip().unique()[:5]]
            report.highlights.append({
                "title": "Há linhas sem moeda reconhecida.",
                "text": (f"{int(unclear.sum())} de {int(valid.sum())} linhas têm a moeda vazia ou ilegível"
                         f"{' (' + ', '.join(read) + ')' if read else ''} e foram tratadas como {report.currency}. "
                         "Se for outra moeda, corrija no arquivo e envie de novo.")})
    else:
        out["currency"] = report.currency

    # 7) Duplicatas exatas: iguais em tudo, também no que o AdHub não usa. Dois produtos ou dois grupos de anúncios
    # podem ter os mesmos números no dia e são linhas diferentes.
    key_cols = ["date", "platform", *DIMENSIONS, "campaign_name", "product", *NUMERIC, "currency"]
    unused = [c for c in src.columns if c != "__row" and c not in out.columns]
    lines = out.loc[valid, key_cols]
    lines = lines[lines.duplicated(keep=False)]
    lines = pd.concat([lines, src.loc[lines.index, unused].astype(str)], axis=1)
    dup = lines.index[lines.duplicated()]
    _add_drop(reasons, "linha duplicada", rows[dup])
    valid[dup] = False

    report.drop_reasons = sorted(
        ({"reason": r, "count": len(v), "rows": sorted(v)[:20]} for r, v in reasons.items()),
        key=lambda d: -d["count"])

    for col in ("impressions", "clicks", "conversions"):
        if col in report.missing_optional:
            report.warnings.append(f"O arquivo não traz {FIELD_LABELS[col]}: as métricas que dependem desse dado "
                                   "ficam sem valor (não viram zero).")

    result = out[valid].copy()
    _highlight_revenue(result, mapping, report)
    _highlight_periods(src[valid], result, report)
    result = recalculate_derived(result)
    ordered = ["date", "platform", *DIMENSIONS, "campaign_name", "product", *METRICS, *FINANCE, *DERIVED,
               "currency", "source_row"]
    return result[ordered].sort_values(["date", "platform"]).reset_index(drop=True)


_TOTAL_LABEL = re.compile(r"\s*(sub\s*|grand\s+)?tota(l|is|ls)\b", re.IGNORECASE)
_TOTAL_ONLY = re.compile(r"\s*((sub|grand)\s*-?\s*)?tota(l|is|ls)(\s+(geral|do dia|da conta))?\s*:?\s*", re.IGNORECASE)


def _summary_rows(src: pd.DataFrame, out: pd.DataFrame, report: ImportReport) -> pd.Series:
    """Linhas de total e de rodapé, que dobrariam a conta. Sem data, só nas pontas do arquivo.

    Uma campanha pode se chamar "Total Fit": com data válida, a linha só sai se os números
    forem mesmo a soma das outras."""
    mask = pd.Series(False, index=src.index)
    cols = [c for c in src.columns if c != "__row" and c != "platform"]
    names = [c for c in dict.fromkeys(["date", "campaign_name", cols[0]]) if c in src.columns]
    for i in [*src.index[:2], *src.index[2:][-10:]]:
        dated = pd.notna(out.at[i, "date"])
        if any(_TOTAL_LABEL.match(str(src.at[i, c])) for c in names):
            mask[i] = not dated or _is_sum_of_others(out, i, mask)
        elif not dated and pd.isna(out.at[i, "ad_spend"]):
            mask[i] = len(cols) > 2 and sum(not _is_missing(src.at[i, c]) for c in cols) == 1
    if "campaign_name" in src.columns:       # subtotal de cada dia: campanha "Total" com data, em qualquer linha
        named = src["campaign_name"].astype(str).str.fullmatch(_TOTAL_ONLY) & ~mask & out["date"].notna()
        if named.any():
            sums = out[~named & ~mask].groupby("date")["ad_spend"].agg(["sum", "size"]).reindex(out.loc[named, "date"])
            spend = out.loc[named, "ad_spend"].to_numpy()
            mask[named[named].index[(sums["size"] > 0) & (abs(sums["sum"] - spend) <= 0.01 * (sums["size"] + 1))]] = True
            left = [str(int(r)) for r in src.loc[named & ~mask, "__row"]]
            if left:
                report.highlights.append({
                    "title": "Há linhas chamadas \"Total\" na conta.",
                    "text": (f"Linha {', '.join(left[:10])}{' e outras' if len(left) > 10 else ''}: o valor não é a soma das "
                             "demais, então entrou como campanha. Se for um total, apague do arquivo e envie de novo.")})
        # total sem rótulo: só a campanha vem vazia
        for i in {src.index[0], src.index[-1]}:
            others = src["campaign_name"].drop(i)[~mask.drop(i)]
            if not mask[i] and _is_missing(src.at[i, "campaign_name"]) and len(others) and not others.map(_is_missing).any():
                mask[i] = _is_sum_of_others(out, i, mask) and (len(others) > 1 or out["date"].nunique() == 1)
    return mask


def _is_sum_of_others(out: pd.DataFrame, i, mask: pd.Series) -> bool:
    others = out.drop(index=i)[~mask.drop(i)]
    compared = [c for c in ("ad_spend", "impressions", "clicks") if pd.notna(out.at[i, c])]
    return ("ad_spend" in compared and out.at[i, "ad_spend"] > 0
            and all(abs(others[c].sum() - out.at[i, c]) <= 0.01 * (len(others) + 1) for c in compared))


def _highlight_revenue(result: pd.DataFrame, mapping: dict, report: ImportReport) -> None:
    """Receita não encontrada fica sem valor; quem importa precisa saber disso e do que sobrou no arquivo."""
    if not len(result) or result["revenue"].notna().any():
        return
    source = next((str(c) for c, t in mapping.items() if t == "revenue"), None)
    if source:
        text = f'A coluna "{source}" foi lida como receita, mas está vazia. Receita e ROAS ficam sem valor (não viram zero).'
    else:
        text = "Nenhuma coluna foi reconhecida como receita. Receita e ROAS ficam sem valor (não viram zero)."
    unused = [c for c in report.columns_ignored if not _RATE_WORDS.search(_column_key(c))]
    if unused:
        listed = ", ".join(f'"{" ".join(c.split())}"' for c in unused[:12])
        text += (f" Colunas do arquivo que não foram usadas: {listed}{' e outras' if len(unused) > 12 else ''}."
                 ' Se uma delas é a receita, troque o título dela por "Receita" e envie de novo.')
    report.highlights.append({"title": "Importado sem receita.", "text": text})


_PERIOD_START = {"date_start", "data_inicio", "start_date", "data_de_inicio", "reporting_starts",
                 "inicio_dos_relatorios", "desde"}
_PERIOD_END = {"date_end", "date_stop", "data_fim", "data_final", "end_date", "data_de_termino", "reporting_ends",
               "termino_dos_relatorios", "ate"}


def _highlight_periods(src: pd.DataFrame, result: pd.DataFrame, report: ImportReport) -> None:
    """Sem detalhamento por dia, cada linha soma o período inteiro e cairia calada no primeiro dia."""
    source = next(c["source"] for c in report.columns_identified if c["target"] == "date")
    end = next((c for c in src.columns if _column_keys(c)[1] in _PERIOD_END), None)
    if not len(result) or end is None or _column_keys(source)[1] not in _PERIOD_START:
        return
    longer = int((parse_dates(src[end], ImportReport("")) > result["date"]).sum())
    if longer:
        report.highlights.append({
            "title": "O arquivo soma períodos, não dias.",
            "text": (f"{longer} de {len(result)} linhas cobrem mais de um dia, e o valor inteiro ficou na data de início. "
                     "Para ver a evolução dia a dia, exporte o relatório com a divisão por dia.")})


def _title_currency(mapping: dict) -> str | None:
    """Moeda escrita no título das colunas de dinheiro, como em "Valor usado (BRL)"."""
    found = {t: _split_currency(c)[1] for c, t in mapping.items() if t in ("ad_spend", "revenue")}
    codes = [found[t] for t in ("ad_spend", "revenue") if found.get(t)]
    if len(set(codes)) > 1:
        raise ImportError_(f"O investimento está em {codes[0]} e a receita em {codes[1]}, o que daria um ROAS errado. "
                           "Exporte as duas colunas na mesma moeda.")
    return codes[0] if codes else None


def _cell_currency(src) -> tuple[str | None, list[str]]:
    """Moeda escrita em todos os valores de investimento, como "US$ 1.234,56", e as que aparecem em algum deles. "$" sozinho não
    diz qual é o dólar ou peso, e zero sem símbolo não contradiz os demais."""
    if "ad_spend" not in src.columns:
        return None, []
    cells = src["ad_spend"][~src["ad_spend"].map(_is_missing)].astype(str)
    codes = cells.str.extract(_CELL_CURRENCY)[0].str.lower().map(CURRENCY_ALIASES)
    found = sorted(codes.dropna().unique())
    every = codes[codes.notna() | cells.str.contains("[1-9]")].notna().all()
    return found[0] if len(found) == 1 and every else None, found


def _resolve_currency(src, valid, report, override, default, in_title):
    if override:
        code = normalize_currency(override)
        if not code:
            raise ImportError_(f"Moeda inválida: {override}. Use um código de 3 letras, como BRL ou USD.")
        if "currency" in src.columns:
            report.warnings.append("A moeda escolhida no envio substituiu a coluna de moeda do arquivo.")
        elif in_title and in_title != code:
            report.warnings.append(f"O título das colunas diz {in_title}, mas vale a moeda escolhida no envio: {code}.")
        elif not in_title and set(_cell_currency(src)[1]) - {code}:
            report.warnings.append(f"Os valores do arquivo estão em {' e '.join(_cell_currency(src)[1])}, mas vale a moeda escolhida no envio: {code}.")
        return code, False
    in_cells, found = (None, []) if in_title else _cell_currency(src)
    in_title = in_title or in_cells
    if "currency" not in src.columns:
        if in_title:
            return in_title, False
        if found:
            report.warnings.append(f"Os valores de investimento misturam moedas ({' e '.join(found)}) e foram somados como se fossem uma só. "
                                   "Inclua uma coluna de moeda no arquivo." if len(found) > 1 else
                                   f"Só parte dos valores de investimento traz a moeda ({found[0]}). Confira a moeda no envio.")
        report.warnings.append(f"O arquivo não informa a moeda. Valores tratados como {default} (provisório).")
        return default, True
    codes = src["currency"].map(normalize_currency)
    counts = codes[valid].value_counts()
    if counts.empty:
        if in_title:
            return in_title, False
        report.warnings.append(f"Coluna de moeda sem valores válidos. Valores tratados como {default} (provisório).")
        return default, True
    main = counts.index[0]
    report.currencies = {str(k): int(v) for k, v in counts.items()}
    if len(counts) > 1:
        report.warnings.append(f"O arquivo mistura moedas ({', '.join(counts.index)}). Todas as linhas foram importadas "
                               "com a própria moeda; cadastre as cotações em Workspaces para somá-las na moeda principal.")
    return main, False
