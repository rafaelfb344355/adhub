import io
import json
import math

import numpy as np
import pandas as pd
import pytest

from services.data_processing import (detect_decimal_mark, detect_separator, normalize_platform,
                                      parse_number, process_file, safe_div)

# --------------------------------------------------------------------------- #
# Unidades
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("value,mark,expected", [
    ("1.234,56", ",", 1234.56), ("1,234.56", ".", 1234.56), ("R$ 1.234,56", ",", 1234.56),
    ("$1,234.56", ".", 1234.56), ("12,5", ",", 12.5), ("12.5", ".", 12.5), ("1.234", ",", 1234.0),
    ("1,234", ".", 1234.0), ("(150,00)", ",", -150.0), ("4,6%", ",", 4.6), ("1 234,56", ",", 1234.56),
    (42, ".", 42.0), (3.5, ",", 3.5),
])
def test_parse_number_formats(value, mark, expected):
    assert parse_number(value, mark) == pytest.approx(expected)


@pytest.mark.parametrize("value", ["", "-", "N/A", "null", None, float("nan")])
def test_parse_number_missing_is_nan_not_zero(value):
    assert math.isnan(parse_number(value, ","))


def test_parse_number_invalid_is_flagged():
    assert parse_number("abc", ".") == "__invalid__"


def test_decimal_mark_detected_from_whole_file():
    br = [pd.Series(["1.234,56", "10,5", "300"])]
    us = [pd.Series(["1,234.56", "10.5", "300"])]
    assert detect_decimal_mark(br, "vírgula") == ","
    assert detect_decimal_mark(us, "ponto e vírgula") == "."
    # Só inteiros ambíguos: segue a convenção do separador
    assert detect_decimal_mark([pd.Series(["1.234", "2.000"])], "ponto e vírgula") == ","


@pytest.mark.parametrize("text,sep", [
    ("a,b,c\n1,2,3\n", ","), ("a;b;c\n1,5;2;3\n", ";"), ("a\tb\tc\n1\t2\t3\n", "\t"),
    ('a,b,c\n"1,5",2,3\n', ","),
])
def test_detect_separator(text, sep):
    assert detect_separator(text) == sep


@pytest.mark.parametrize("raw,expected", [
    ("Facebook", "Meta Ads"), ("instagram", "Meta Ads"), ("FB Ads", "Meta Ads"), ("Meta", "Meta Ads"),
    ("Google", "Google Ads"), ("AdWords", "Google Ads"), ("YouTube", "YouTube Ads"),
    ("TikTok", "TikTok Ads"), ("Tik Tok Ads", "TikTok Ads"), ("LinkedIn", "LinkedIn Ads"), ("Orkut Ads", None), ("Mercado Livre", "Mercado Ads"), ("bing", "Microsoft Advertising"), ("", None),
])
def test_normalize_platform(raw, expected):
    assert normalize_platform(raw) == expected


def test_safe_div_never_returns_inf_or_fake_zero():
    out = safe_div(pd.Series([10, 10, np.nan, 0]), pd.Series([2, 0, 5, np.nan]))
    assert out[0] == 5 and all(math.isnan(x) for x in out[1:])


# --------------------------------------------------------------------------- #
# Arquivos completos
# --------------------------------------------------------------------------- #

BR_CSV = """Data;Plataforma;Tipo de campanha;Setor;País;Impressões;Cliques;Investimento;Conversões;Receita;CTR
15/03/2024;Facebook;Conversão;E-commerce;Brasil;12.500;340;1.234,56;12;5.678,90;2,72%
16/03/2024;Instagram;Conversão;E-commerce;Brasil;8.000;100;500,00;5;2.000,00;1,25%
17/03/2024;Google;Search;E-commerce;Brasil;20.000;800;2.000,00;40;9.000,00;4%
"""


def test_brazilian_csv_end_to_end():
    df, r = process_file(BR_CSV.encode("utf-8"), "relatorio.csv")
    assert r.status == "success" and r.rows_imported == 3
    assert r.separator == "ponto e vírgula" and r.decimal_mark == ","
    assert set(df["platform"]) == {"Meta Ads", "Google Ads"}           # FB + IG unificados
    first = df.iloc[0]
    assert first["date"] == pd.Timestamp("2024-03-15")                # dd/mm
    assert first["impressions"] == 12500 and first["ad_spend"] == pytest.approx(1234.56)
    assert first["ctr"] == pytest.approx(340 / 12500 * 100)          # recalculado, em %
    assert first["roas"] == pytest.approx(5678.90 / 1234.56)
    assert "ctr" in r.derived_recalculated
    assert first["country"] == "Brasil"


def test_latin1_encoding_is_supported():
    df, r = process_file(BR_CSV.encode("cp1252"), "relatorio.csv")
    assert r.status == "success" and r.encoding == "cp1252"
    assert df.iloc[0]["campaign_type"] == "Conversão"


def test_tsv_and_txt():
    tsv = "date\tplatform\tad_spend\trevenue\n2024-01-01\tTikTok\t100.5\t300\n"
    df, r = process_file(tsv.encode(), "dados.tsv")
    assert r.status == "success" and df.iloc[0]["roas"] == pytest.approx(300 / 100.5)
    df, r = process_file(tsv.encode(), "dados.txt")
    assert r.status == "success" and r.separator == "tabulação"


def test_invalid_rows_are_dropped_with_reasons():
    csv = """date,platform,impressions,clicks,ad_spend,conversions,revenue
2024-01-01,Google Ads,1000,10,50,1,100
not-a-date,Google Ads,1000,10,50,1,100
2024-01-03,Orkut Ads,1000,10,50,1,100
2024-01-04,Meta Ads,1000,10,,1,100
2024-01-05,Meta Ads,1000,10,-5,1,100
2024-01-06,Meta Ads,100,500,50,1,100
2024-01-07,Meta Ads,1000,abc,50,1,100
2024-01-01,Google Ads,1000,10,50,1,100
"""
    df, r = process_file(csv.encode(), "x.csv")
    assert r.status == "partial" and r.rows_total == 8 and r.rows_imported == 1 and r.rows_dropped == 7
    reasons = {d["reason"]: d for d in r.drop_reasons}
    assert reasons["data ausente ou inválida"]["rows"] == [3]       # linha no arquivo (cabeçalho = 1)
    assert reasons["plataforma ausente ou não reconhecida"]["rows"] == [4]
    assert reasons["investimento ausente"]["rows"] == [5]
    assert reasons["valor negativo"]["rows"] == [6]
    assert reasons["cliques maiores que impressões"]["rows"] == [7]
    assert reasons["valor numérico inválido"]["rows"] == [8]
    assert reasons["linha duplicada"]["rows"] == [9]
    assert any("Orkut Ads" in w for w in r.warnings)


@pytest.mark.parametrize("column", ["Produto", "Moeda", "Novos clientes", "Grupo de anúncios"])
def test_same_numbers_in_another_product_or_ad_group_are_not_a_duplicate(column):
    a, b = {"Moeda": ("BRL", "USD"), "Novos clientes": (1, 2)}.get(column, ("Panela", "Frigideira"))
    rows = [f"2025-01-01,Google,Marca,10,{v}" for v in (a, a, b)] + [f"2025-01-02,Google,Marca,5,{a}"]
    df, r = process_file((f"Data,Plataforma,Campanha,Investimento,{column}\n" + "\n".join(rows)).encode(), "x.csv")
    assert df["ad_spend"].sum() == 25 and r.rows_imported == 3
    assert r.drop_reasons == [{"reason": "linha duplicada", "count": 1, "rows": [3]}]       # só a cópia exata


@pytest.mark.parametrize("dates,kept,order", [
    (["15/01/2025", "01/15/2025", "05/02/2025"], ["2025-01-15", "2025-02-05"], "dia/mês/ano"),
    (["01/15/2025", "01/16/2025", "02/05/2025", "17/01/2025"], ["2025-01-15", "2025-01-16", "2025-02-05"], "mês/dia/ano"),
])
def test_date_in_the_other_order_is_not_swapped_silently(dates, kept, order):
    csv = "Data,Plataforma,Custo\n" + "".join(f"{d},Google,1{i}\n" for i, d in enumerate(dates))
    df, r = process_file(csv.encode(), "x.csv")
    assert list(df["date"].dt.strftime("%Y-%m-%d")) == kept and r.date_order == order
    assert r.drop_reasons[0]["reason"] == "data ausente ou inválida" and r.drop_reasons[0]["count"] == 1
    assert any(f"lidas como {order}" in w and "1 linha tem um mês" in w for w in r.warnings)


@pytest.mark.parametrize("text,expected", [
    ("2 de janeiro de 2025", "2025-01-02"), ("1 de fev. de 2025", "2025-02-01"), ("1º de Março de 2025", "2025-03-01"),
    ("05/dez/2024", "2024-12-05"), ("3-set-24", "2024-09-03"), ("Jan 4, 2025", "2025-01-04"), ("5 May 2025", "2025-05-05"),
    ("31 de fevereiro de 2025", None), ("3 июня 2025", None), ("1 de jan. de 2025 - 7 de jan. de 2025", None),      # não existe; período
])
def test_dates_spelled_out(text, expected):
    df, r = process_file(f'Data,Plataforma,Custo\n"{text}",Google,10\n'.encode(), "x.csv")
    assert list(df["date"].astype(str)) == ([expected] if expected else []) and r.date_order == "dia/mês/ano"


def test_report_points_to_the_line_of_the_file():
    csv = 'Relatório\n\nData,Plataforma,Campanha,Custo\n\n2025-01-01,Google,"Marca\nVerão",10\n  \nxx,Google,B,10\n'
    df, r = process_file(csv.encode(), "x.csv")
    assert list(df["source_row"]) == [5] and r.drop_reasons[0]["rows"] == [8]
    sheet = io.BytesIO()
    pd.DataFrame([["Data", "Plataforma", "Custo"], ["2025-01-01", "Google", 10], [None] * 3, ["xx", "Google", 10]]
                 ).to_excel(sheet, index=False, header=False)
    df, r = process_file(sheet.getvalue(), "x.xlsx")
    assert list(df["source_row"]) == [2] and r.drop_reasons[0]["rows"] == [4] and r.rows_total == 2


def test_missing_values_are_not_zero():
    csv = "date,platform,ad_spend,impressions,clicks,revenue\n2024-01-01,Google Ads,100,,,\n2024-01-02,Google Ads,0,1000,0,0\n"
    df, r = process_file(csv.encode(), "x.csv")
    a, b = df.iloc[0], df.iloc[1]
    assert math.isnan(a["impressions"]) and math.isnan(a["revenue"]) and math.isnan(a["ctr"])
    assert math.isnan(a["roas"])                       # receita ausente != ROAS 0
    assert b["clicks"] == 0 and b["ctr"] == 0          # zero real continua zero
    assert math.isnan(b["roas"]) and math.isnan(b["cpc"])  # divisão por zero -> NaN
    assert math.isnan(a["conversions"]) and "conversions" in r.missing_optional


def test_missing_required_columns_fail_clearly():
    _, r = process_file(b"data,canal\n2024-01-01,Google\n", "x.csv")
    assert r.status == "failed" and r.missing_required == ["ad_spend"]
    assert "investimento" in r.errors[0]


def test_optional_dimensions_default_to_not_informed():
    df, r = process_file(b"date,platform,spend\n2024-01-01,google,10\n", "x.csv")
    assert df.iloc[0]["industry"] == "Não informado" and "industry" in r.missing_optional


def test_json_list_wrapped_and_lines():
    rows = [{"data": "2024-02-01", "canal": "Meta", "gasto": 10, "receita": 40}]
    for payload in (json.dumps(rows), json.dumps({"data": rows}), "\n".join(json.dumps(x) for x in rows)):
        df, r = process_file(payload.encode(), "x.json")
        assert r.status == "success", r.errors
        assert df.iloc[0]["roas"] == 4.0


def test_xlsx_with_native_and_text_numbers():
    frame = pd.DataFrame({"Data": [pd.Timestamp("2024-05-01"), pd.Timestamp("2024-05-02")],
                          "Plataforma": ["TikTok", "Instagram"],
                          "Investimento": [1500.25, "2.000,50"],
                          "Receita": [4500, "6.001,50"]})
    buf = io.BytesIO()
    frame.to_excel(buf, index=False)
    df, r = process_file(buf.getvalue(), "planilha.xlsx")
    assert r.status == "success", r.errors
    assert df["ad_spend"].tolist() == [1500.25, 2000.50]
    assert df.iloc[1]["platform"] == "Meta Ads"


def test_us_dates_detected_when_unambiguous():
    csv = "date,platform,ad_spend\n03/25/2024,Google,10\n04/01/2024,Google,10\n"
    df, r = process_file(csv.encode(), "x.csv")
    assert r.date_order == "mês/dia/ano"
    assert df["date"].tolist() == [pd.Timestamp("2024-03-25"), pd.Timestamp("2024-04-01")]


def test_currency_column_and_mixed_currencies():
    csv = "date,platform,ad_spend,moeda\n2024-01-01,Google,10,BRL\n2024-01-02,Google,10,BRL\n2024-01-03,Google,10,USD\n"
    df, r = process_file(csv.encode(), "x.csv")
    # Todas as linhas entram, cada uma com a sua moeda; a conversão usa as cotações do workspace
    assert r.currency == "BRL" and not r.currency_assumed and r.rows_imported == 3
    assert list(df["currency"]) == ["BRL", "BRL", "USD"] and r.currencies == {"BRL": 2, "USD": 1}
    assert any("mistura moedas" in w for w in r.warnings)


def test_finance_and_product_columns():
    csv = ("data;plataforma;produto;investimento;receita;custo_produtos;outros_custos;novos_clientes;conversoes\n"
           "01/01/2024;Google;Tênis X;100;500;200;30;4;5\n02/01/2024;Google;Tênis X;100;400;;;;4\n")
    df, r = process_file(csv.encode(), "x.csv")
    assert r.rows_imported == 2
    assert df["product"].tolist() == ["Tênis X", "Tênis X"]
    assert df["cogs"].iloc[0] == 200 and df["other_costs"].iloc[0] == 30 and df["new_customers"].iloc[0] == 4
    assert df["cogs"].isna().iloc[1]                      # ausente continua ausente, nunca zero
    neg = "date,platform,ad_spend,cogs\n2024-01-01,Google,10,-5\n"
    assert process_file(neg.encode(), "n.csv")[1].rows_dropped == 1


def test_currency_override_and_default():
    csv = b"date,platform,ad_spend\n2024-01-01,Google,10\n"
    _, r = process_file(csv, "x.csv")
    assert r.currency == "BRL" and r.currency_assumed
    _, r = process_file(csv, "x.csv", default_currency="EUR")            # moeda principal do workspace
    assert r.currency == "EUR" and r.currency_assumed
    _, r = process_file(csv, "x.csv", currency_override="usd")
    assert r.currency == "USD" and not r.currency_assumed


def test_fuzzy_column_match_is_reported():
    df, r = process_file(b"date,platfrom,ad_spend\n2024-01-01,Google,10\n", "x.csv")
    assert r.status == "success"
    assert any(c["method"] == "aproximado" and c["target"] == "platform" for c in r.columns_identified)


@pytest.mark.parametrize("name,raw,msg", [
    ("x.pdf", b"%PDF", "não suportado"), ("x.csv", b"", "vazio"),
    ("x.xlsx", b"not a zip", "corrompido"), ("x.json", b"{bad json", "JSON inválido"),
])
def test_unreadable_files_fail_without_exception(name, raw, msg):
    _, r = process_file(raw, name)
    assert r.status == "failed" and msg in r.errors[0]


def test_formula_like_text_is_kept_as_plain_text():
    # Nomes de campanha vindos do arquivo são dados; ficam como texto (exportações tratam escape).
    df, _ = process_file(b"date,platform,ad_spend,campaign\n2024-01-01,Google,10,=HYPERLINK(1)\n", "x.csv")
    assert df.iloc[0]["campaign_name"] == "=HYPERLINK(1)"


def test_sample_dataset_matches_source_totals():
    raw = open("sample_data/global_ads_performance_dataset.csv", "rb").read()
    df, r = process_file(raw, "global_ads_performance_dataset.csv")
    src = pd.read_csv(io.BytesIO(raw))
    assert r.status == "success" and r.rows_imported == 1800
    assert df["ad_spend"].sum() == pytest.approx(src["ad_spend"].sum())
    assert df["revenue"].sum() == pytest.approx(src["revenue"].sum())
    assert r.period_start == "2024-01-01" and r.period_end == "2024-12-30"


# --------------------------------------------------------------------------- #
# Relatórios como cada plataforma exporta (N7, B-01, B-02, V-49)
# Os títulos do Meta em inglês foram conferidos em documentação de terceiro; os demais foram
# montados de memória, pois ainda falta um arquivo real de cada plataforma.
# --------------------------------------------------------------------------- #

def targets(report):
    return {c["target"]: c["source"] for c in report.columns_identified}


EXPORTS = {
    "Meta Ads (pt)": ("Nome da campanha,Dia,Resultados,Custo por resultados,Valor usado (BRL),Impressões,Cliques (todos),Cliques no link,"
                      "CPM (custo por 1.000 impressões) (BRL),Compras,Valor de conversão da compra,Início dos relatórios\n"
                      'P,2025-01-01,99,1,1234.56,12345,900,343,100,10,5000.50,2025-01-01\n'
                      'P,2025-01-15,99,1,200.10,2000,900,50,100,4,800.00,2025-01-01\n'),
    "Meta Ads (en)": ("Reporting starts,Reporting ends,Campaign name,Day,Amount spent (BRL),Impressions,Link clicks,Purchases,"
                      "Cost per purchase,Purchases conversion value\n"
                      "2025-01-01,2025-01-31,P,2025-01-01,1234.56,12345,343,10,1,5000.50\n"
                      "2025-01-01,2025-01-31,P,2025-01-15,200.10,2000,50,4,1,800.00\n"),
    "Google Ads": ("Relatório de campanhas\n1 de janeiro de 2025 - 31 de janeiro de 2025\n"
                   "Dia,Campanha,Código da moeda,Custo / conv.,Valor / conv.,Custo,Impr.,Cliques,Conversões,Valor conv.,Valor conv. / custo\n"
                   '2025-01-01,M,BRL,"123,46","500,05","1.234,56",12.345,343,"10,00","5.000,50","4,05"\n'
                   '2025-01-15,M,BRL,"50,03","200,00","200,10",2.000,50,"4,00","800,00","4,00"\n'
                   'Total: Campanhas, --,BRL,"102,48","414,32","1.434,66",14.345,393,"14,00","5.800,50","4,04"\n'),
    "TikTok Ads": ("Campaign ID,Campaign name,By Day,Currency,Cost per conversion,Cost,Impressions,Clicks (destination),Conversions,Total purchase value\n"
                   "1,V,2025-01-01,BRL,123.46,1234.56,12345,343,10,5000.50\n1,V,2025-01-15,BRL,50.03,200.10,2000,50,4,800\n"
                   "Total of 2 results,-,-,BRL,102.48,1434.66,14345,393,14,5800.50\n"),
    "Mercado Ads": ('Relatório de Product Ads;;;;;;\nData;Campanha;Impressões;Cliques;"Investimento\n(Moeda local)";"Receita\n(Moeda local)";'
                    '"ROAS\n(Receitas / Investimento)";Vendas por Product Ads\n'
                    "01/01/2025;P;12345;343;1234,56;5000,50;4,05;10\n15/01/2025;P;2000;50;200,10;800,00;4;4\n"),
    "Shopee Ads": ("Todos os Anúncios - Shopee Brasil\nPeríodo,01/01/2025 - 31/01/2025\n\n"
                   "Data,Nome do Anúncio,Impressões,Cliques,Conversões,Custo por Conversão,GMV,Despesas\n"
                   "01/01/2025,Panela,12345,343,10,123.46,5000.50,1234.56\n15/01/2025,Panela,2000,50,4,50.03,800.00,200.10\n"),
    "Magalu Ads": ("Data;Campanha;Impressões;Cliques;Investimento (R$);Pedidos;Receita (R$);ACOS\n"
                   "01/01/2025;G;12345;343;1234,56;10;5000,50;24,7%\n15/01/2025;G;2000;50;200,10;4;800,00;25,0%\n"),
}


@pytest.mark.parametrize("name", EXPORTS)
def test_single_platform_export_is_imported_with_file_platform(name):
    platform = name.split(" (")[0]
    df, r = process_file(EXPORTS[name].encode(), "export.csv", file_platform=platform)
    assert r.status == "success" and r.errors == [] and r.highlights == []
    assert r.rows_total == r.rows_imported == 2 and set(df["platform"]) == {platform}
    sums = df[["ad_spend", "revenue", "impressions", "clicks", "conversions"]].sum().round(2).tolist()
    assert sums == [1434.66, 5800.50, 14345, 393, 14]
    assert df["date"].dt.day.tolist() == [1, 15] and r.currency == "BRL"


def test_export_without_platform_says_what_is_missing():
    _, r = process_file(b"Day,Amount spent (USD)\n2024-01-01,10\n", "x.csv")
    assert r.missing_required == ["platform"]
    assert "qual plataforma" in r.errors[0] and "Escolha a plataforma no envio" in r.errors[0]
    _, r = process_file(b"Campaign,Results\nA,10\n", "x.csv", file_platform="Meta Ads")
    assert "data (por exemplo" in r.errors[0] and "investimento (por exemplo" in r.errors[0]
    assert "ad_spend" not in r.errors[0]


def test_file_platform_does_not_replace_the_platform_column():
    df, r = process_file(b"date,platform,ad_spend\n2024-01-01,Google,10\n", "x.csv", file_platform="Meta Ads")
    assert df["platform"].tolist() == ["Google Ads"] and any("não foi usada" in w for w in r.warnings)


def test_currency_in_column_title():
    csv = "date,platform,Amount spent (USD),Purchases conversion value (USD)\n2024-01-01,Meta,10,40\n"
    df, r = process_file(csv.encode(), "x.csv")
    assert (r.currency, r.currency_assumed, df["currency"].tolist(), df["roas"].tolist()) == ("USD", False, ["USD"], [4.0])
    _, r = process_file(csv.encode(), "x.csv", currency_override="EUR")      # a escolha no envio vale mais
    assert r.currency == "EUR" and any("USD" in w and "EUR" in w for w in r.warnings)
    _, r = process_file(b"date,platform,Cost (USD),currency\n2024-01-01,Meta,10,BRL\n", "x.csv")
    assert r.currency == "BRL"                                               # e a coluna de moeda também
    _, r = process_file(b"date,platform,Cost ($)\n2024-01-01,Meta,10\n", "x.csv")
    assert r.rows_imported == 1 and r.currency_assumed                      # "$" não diz qual moeda é
    _, r = process_file(b"date,platform,Cost (USD),Revenue (BRL)\n2024-01-01,Meta,10,40\n", "x.csv")
    assert r.status == "failed" and "mesma moeda" in r.errors[0]


def test_synonyms_do_not_steal_other_columns():
    csv = ("Dia,Plataforma,Custo por compra,Custo do produto,Custo,Custo total,Taxa de conversão,Conversões,Valor por conversão,Valor conv.,Vendas\n"
           "2024-01-01,Google,7,30,100,130,5,4,200,800,4\n")
    df, r = process_file(csv.encode(), "x.csv")
    assert df.iloc[0][["ad_spend", "cogs", "conversions", "revenue"]].tolist() == [100, 30, 4, 800]
    assert targets(r)["cpa"] == "Custo por compra" and "Valor por conversão" in r.columns_ignored
    _, r = process_file(b"Dia,Plataforma,Custo,Valor / conv.\n2024-01-01,Google,10,20\n", "x.csv")
    assert "revenue" in r.missing_optional                                  # média por conversão não é receita


def test_title_lines_before_header_keep_file_row_numbers():
    csv = "Relatório de campanhas\n1 a 31 de janeiro\n\nDia,Plataforma,Custo\n2024-01-01,Google,10\nontem,Google,10\n"
    df, r = process_file(csv.encode(), "x.csv")
    assert df["source_row"].tolist() == [5] and r.drop_reasons[0]["rows"] == [6]
    frame = pd.DataFrame([["Relatório de campanhas", None, None], [None, None, None], ["Dia", "Plataforma", "Custo"],
                          [pd.Timestamp("2024-01-01"), "Google", 10], ["Total", None, 10]])
    buf = io.BytesIO()
    frame.to_excel(buf, index=False, header=False)
    df, r = process_file(buf.getvalue(), "x.xlsx")
    assert r.status == "success" and df["ad_spend"].tolist() == [10] and df["source_row"].tolist() == [4]


def test_total_row_is_not_counted():
    head = "Campanha,Dia,Plataforma,Custo,Impressões\n"
    rows = "Total Fit,2024-01-01,Meta,10,100\nB,2024-01-02,Meta,20,200\n"
    for total in ("Total,,,30,300\n", "Total geral,2024-01-02,Meta,30,300\n", ",2024-01-01,Meta,30,300\n", "© 2024 Empresa,,,,\n"):
        df, r = process_file((head + rows + total).encode(), "x.csv")
        assert (r.status, r.rows_total, df["ad_spend"].sum()) == ("success", 2, 30), total
        assert any("linha 4" in w for w in r.warnings)
    df, r = process_file((head + "B,2024-01-02,Meta,20,200\nTotal Fit,2024-01-01,Meta,10,100\n").encode(), "x.csv")
    assert df["ad_spend"].sum() == 30 and r.rows_total == 2                 # campanha chamada "Total Fit" fica


def test_unrecognized_revenue_is_highlighted_with_unused_columns():
    df, r = process_file(b"date,platform,ad_spend,Dinheiro que entrou\n2024-01-01,Google,10,90\n", "x.csv")
    assert df["revenue"].isna().all() and r.status == "success"
    assert "Dinheiro que entrou" in r.highlights[0]["text"] and "sem receita" in r.highlights[0]["title"]
    _, r = process_file(b"date,platform,ad_spend,revenue\n2024-01-01,Google,10,\n", "x.csv")
    assert "está vazia" in r.highlights[0]["text"]
    assert process_file(b"date,platform,ad_spend,revenue\n2024-01-01,Google,10,0\n", "x.csv")[1].highlights == []


def test_period_totals_are_highlighted():
    csv = "Reporting starts,Reporting ends,Amount spent (BRL),Purchases conversion value\n2025-01-01,2025-01-31,100,300\n"
    _, r = process_file(csv.encode(), "x.csv", file_platform="Meta Ads")
    assert r.rows_imported == 1 and "períodos" in r.highlights[0]["title"]


def test_report_messages_have_no_internal_names_or_english():
    texts = []
    for name, raw in [("x.csv", bytes(range(256)) * 20), ("x.csv", b"PK\x03\x04abc"), ("x.csv", b"a,b\r\n1,2\n"),
                      ("x.csv", b"date,platform,ad_spend\n2024-01-01,Google,10\n2024-01-02,Google,10,5\n"),
                      ("x.csv", b"Campanha,Cliques\nA,1\n"),
                      ("x.csv", b"date,platfrom,ad_spend,cliks\n2024-01-01,Google,10,1.5\n2024-01-02,Google,,1\n")]:
        _, r = process_file(raw, name)
        texts += r.errors + r.warnings + [d["reason"] for d in r.drop_reasons] + [h["text"] for h in r.highlights]
    joined = " ".join(texts)
    for internal in ("ad_spend", "impressions", "clicks'", "conversions", "(data)", "new-line", "Expected", "field"):
        assert internal not in joined, internal
    assert "não parece ser um CSV" in joined and "A linha 3 tem 4 colunas" in joined


@pytest.mark.parametrize("name,rows,sums", [
    ("demo_loja_brasil_2025.csv", 4380, [970183.17, 5027571.56, 112321759, 1512603, 35691]),
    ("global_ads_performance_dataset.csv", 1800, [11108749.09, 54183330.81, 185254234, 7132816, 326812]),
])
def test_sample_files_import_as_before(name, rows, sums):
    df, r = process_file(open(f"sample_data/{name}", "rb").read(), name)
    assert r.status == "success" and len(df) == r.rows_total == rows and r.highlights == []
    assert df[["ad_spend", "revenue", "impressions", "clicks", "conversions"]].sum().round(2).tolist() == sums


@pytest.mark.parametrize("other,main", [("vendas", "receita"), ("receita", "vendas")])
def test_main_name_wins_over_synonym_in_any_order(other, main):
    values = {"receita": "6500", "vendas": "12"}
    csv = f"data;plataforma;custo;investimento;{other};{main}\n01/01/2025;Google;30;100;{values[other]};{values[main]}\n"
    df, r = process_file(csv.encode(), "x.csv")
    assert df.iloc[0][["ad_spend", "revenue"]].tolist() == [100, 6500]
    assert any('foi usada a coluna "receita"' in w for w in r.warnings)


@pytest.mark.parametrize("days", [("2025/01/02", "2025/01/05", "2025/01/31"), ("20250102", "20250105", "20250131"),
                                  ("2025.01.02", "2025/01/05 10:00", "2025-01-31T08:00:00")])
def test_year_first_dates_are_not_swapped(days):
    df, r = process_file(("date,platform,ad_spend\n" + "".join(f"{d},Google,10\n" for d in days)).encode(), "x.csv")
    assert df["date"].dt.strftime("%d/%m/%Y").tolist() == ["02/01/2025", "05/01/2025", "31/01/2025"]
    assert r.date_order == "ano-mês-dia" and not any("ambíguas" in w for w in r.warnings)


def test_impossible_and_absurd_dates_are_dropped_with_the_line(monkeypatch):
    monkeypatch.setattr("services.data_processing._today", lambda: pd.Timestamp("2025-06-01"))
    days = ["10/01/2025", "10/01/0205", "10/01/1900", "10/01/2035", "10/01/2205", "31/02/2025"]
    csv = "data;plataforma;investimento\n" + "".join(f"{d};Google;10\n" for d in days)
    df, r = process_file(csv.encode(), "x.csv")
    assert len(df) == 1 and r.period_end == "2025-01-10" and r.highlights[0]["title"] == "Importado sem receita."
    rows = {d["reason"]: d["rows"] for d in r.drop_reasons}
    assert rows["data ausente ou inválida"] == [3, 7]
    assert next(v for k, v in rows.items() if "fora da faixa" in k) == [4, 5, 6]


def test_near_future_dates_are_kept_and_highlighted(monkeypatch):
    monkeypatch.setattr("services.data_processing._today", lambda: pd.Timestamp("2025-06-01"))
    df, r = process_file(b"date,platform,ad_spend,revenue\n2025-05-31,Google,10,20\n2025-12-31,Google,10,20\n", "x.csv")
    assert len(df) == 2 and "31/12/2025" in r.highlights[0]["text"]


def test_mixed_decimal_marks_are_read_right_and_reported():
    csv = "data;plataforma;investimento\n01/01/2025;Google;1234,56\n02/01/2025;Google;200.10\n03/01/2025;Google;300,00\n04/01/2025;Google;1.500\n"
    df, r = process_file(csv.encode(), "x.csv")
    assert df["ad_spend"].tolist() == [1234.56, 200.10, 300.0, 1500.0]
    assert any("mistura vírgula e ponto" in w and "decimal: 3." in w for w in r.warnings)
    assert parse_number("1,234.56", ",") == 1234.56 and parse_number("0.500", ",") == 0.5
    assert parse_number("1.23.4", ",") == "__invalid__"
    _, r = process_file(csv.replace("200.10", "200,10").encode(), "x.csv")
    assert not any("mistura" in w for w in r.warnings)


def test_total_row_with_date_and_platform_is_not_a_campaign():
    head = "date,platform,campaign,ad_spend,revenue\n"
    csv = head + "2025-01-01,Google,A,100,1\n2025-01-01,Google,B,50,1\n2025-01-31,Google,Total,150,2\n"
    df, r = process_file(csv.encode(), "x.csv")
    assert df["ad_spend"].sum() == 150 and r.status == "success" and any("linha 4" in w for w in r.warnings)
    daily = head + "".join(f"2025-01-{d:02d},Google,A,100,1\n2025-01-{d:02d},Google,B,{d},1\n2025-01-{d:02d},Google,Total,{100 + d},2\n"
                           for d in range(1, 21))                            # um total por dia, no meio do arquivo
    df, r = process_file(daily.encode(), "x.csv")
    assert df["ad_spend"].sum() == 20 * 100 + 210 and set(df["campaign_name"]) == {"A", "B"}
    df, r = process_file((head + "2025-01-01,Google,A,100,1\n2025-01-01,Google,Total,70,2\n").encode(), "x.csv")
    assert len(df) == 2 and "Linha 3" in r.highlights[0]["text"]             # não é a soma: entra, mas avisa


def test_currency_written_in_words_and_unreadable_currency():
    values = ["BRL", "R$", "Dólar", "xx1", ""]
    csv = "data;plataforma;investimento;receita;moeda\n" + "".join(f"0{i + 1}/01/2025;Google;100;1;{v}\n" for i, v in enumerate(values))
    df, r = process_file(csv.encode(), "x.csv")
    assert df["currency"].tolist() == ["BRL", "BRL", "USD", "BRL", "BRL"]
    assert '2 de 5 linhas' in r.highlights[0]["text"] and '"xx1"' in r.highlights[0]["text"]


@pytest.mark.parametrize("raw,expected", [
    ("Amazonas FM", None), ("Bingo Ads", None), ("Metabase", None), ("Google Orgânico", None), ("Instagram orgânico", None),
    ("facebook_feed", "Meta Ads"), ("Google Ads - Search", "Google Ads"), ("FacebookAds", "Meta Ads"),
    ("Amazon Sponsored Products", "Amazon Ads"),
])
def test_similar_platform_names_are_not_absorbed(raw, expected):
    assert normalize_platform(raw) == expected


def workbook(**sheets):
    buf = io.BytesIO()
    with pd.ExcelWriter(buf) as writer:
        for name, rows in sheets.items():
            pd.DataFrame(rows).to_excel(writer, sheet_name=name, index=False, header=False)
    return buf.getvalue()


def test_sheet_that_was_read_is_reported():
    head = ["Data", "Plataforma", "Investimento", "Receita"]
    jan, feb = ([head, [pd.Timestamp(f"2025-0{m}-01"), "Google", 100 * m, 300]] for m in (1, 2))
    df, r = process_file(workbook(Janeiro=jan, Fevereiro=feb), "x.xlsx")
    assert df["ad_spend"].tolist() == [100]
    assert "Janeiro" in r.highlights[0]["title"] and "Fevereiro" in r.highlights[0]["text"]
    df, r = process_file(workbook(Capa=[["Relatório da loja"], ["Janeiro"]], Dados=jan), "x.xlsx")       # capa antes dos dados
    assert df["ad_spend"].tolist() == [100] and r.highlights == []
    assert any('"Dados"' in w and '"Capa"' in w for w in r.warnings)
    _, r = process_file(workbook(Dados=jan), "x.xlsx")
    assert r.highlights == [] and not any("aba" in w for w in r.warnings)


@pytest.mark.parametrize("cells,currency,assumed", [
    (("US$ 10,00", "US$ 1.234,56"), "USD", False), (("R$ 10,00", "R$ 20,00"), "BRL", False), (("€ 10,00", "€ 20,00"), "EUR", False),
    (("$ 10,00", "$ 20,00"), "BRL", True), (("AR$ 10,00", "AR$ 20,00"), "BRL", True), (("US$ 10,00", "R$ 20,00"), "BRL", True),
    (("US$ 10,00", "0"), "USD", False), (("US$ 10,00", "20,00"), "BRL", True)])
def test_currency_symbol_next_to_every_value(cells, currency, assumed):
    """B-16: "Detectar no arquivo" ignorava o US$ escrito em todas as células e lia como real."""
    raw = "data;plataforma;campanha;investimento;receita\n" + "".join(f"2026-01-0{i};Google;A;{v};{v}\n" for i, v in enumerate(cells, 1))
    _, report = process_file(raw.encode(), "a.csv")
    assert (report.currency, report.currency_assumed) == (currency, assumed)


@pytest.mark.parametrize("cells,choice,warning", [
    (("US$ 10,00", "20,00"), None, "Só parte dos valores de investimento traz a moeda (USD)"),
    (("US$ 10,00", "R$ 20,00"), None, "misturam moedas (BRL e USD)"),
    (("US$ 10,00", "US$ 20,00"), "BRL", "Os valores do arquivo estão em USD, mas vale a moeda escolhida no envio: BRL")])
def test_currency_symbol_that_does_not_settle_the_currency_is_reported(cells, choice, warning):
    raw = "data;plataforma;campanha;investimento;receita\n" + "".join(f"2026-01-0{i};Google;A;{v};30\n" for i, v in enumerate(cells, 1))
    _, report = process_file(raw.encode(), "a.csv", currency_override=choice)
    assert report.currency == "BRL" and sum(warning in w for w in report.warnings) == 1


@pytest.mark.parametrize("rows,start", [(1, "1 linha com mais conversões que cliques"), (2, "2 linhas com mais conversões que cliques")])
def test_warnings_agree_in_number(rows, start):
    lines = ["data,plataforma,campanha,investimento,receita,cliques,conversoes"]
    lines += [f"2024-03-{i + 1:02d},Google,A,10,50,2,{5 if i < rows else 1}" for i in range(4)]
    _, r = process_file("\n".join(lines).encode(), "x.csv")
    assert any(w.startswith(start) for w in r.warnings), r.warnings
