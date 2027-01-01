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
    assert reasons["investimento (ad_spend) ausente"]["rows"] == [5]
    assert reasons["valor negativo"]["rows"] == [6]
    assert reasons["cliques maiores que impressões"]["rows"] == [7]
    assert reasons["valor numérico inválido"]["rows"] == [8]
    assert reasons["linha duplicada"]["rows"] == [9]
    assert any("Orkut Ads" in w for w in r.warnings)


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
