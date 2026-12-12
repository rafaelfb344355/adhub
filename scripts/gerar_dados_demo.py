"""Gera a base de demonstração do AdHub: uma loja fictícia brasileira em 2025.

Por que uma base gerada, e não a antiga (global_ads_performance_dataset.csv)?
A base antiga não tem sazonalidade, tem ~4 linhas por campanha no ano e ROAS
pouco realistas, então previsão, alertas e anomalias "rodam" mas não provam nada.

Esta base é sintética, mas com comportamento conhecido (gabarito):
  - sazonalidade semanal (fim de semana forte em marketplaces) e anual
    (Dia das Mães, Dia dos Pais, Black Friday, Natal, janeiro fraco);
  - níveis de ROAS e CPC coerentes com cada tipo de plataforma;
  - três eventos plantados, listados em sample_data/GABARITO_DEMO.md, para medir
    se o detector de anomalias e a classificação acertam (recall do detector).

Uso: python scripts/gerar_dados_demo.py   (semente fixa: o arquivo sai sempre igual)
Saída: sample_data/demo_loja_brasil_2025.csv, no formato que o Excel brasileiro
exporta (separador ";" e vírgula decimal), para mostrar a importação em PT-BR.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

SEED = 20250101
OUT = Path(__file__).resolve().parent.parent / "sample_data" / "demo_loja_brasil_2025.csv"

# Campanhas: (plataforma, campanha, tipo, produto, gasto diário base em R$, CPC base, taxa de conversão, ticket médio, CTR)
CAMPAIGNS = [
    ("Google Ads", "Pesquisa - Marca", "Search", "Linha completa", 120, 0.45, 0.050, 165, 0.120),
    ("Google Ads", "Pesquisa - Panelas", "Search", "Panelas", 260, 1.10, 0.021, 210, 0.055),
    ("Google Ads", "Shopping - Utilidades", "Shopping", "Utilidades", 300, 0.80, 0.028, 120, 0.012),
    ("Meta Ads", "Remarketing - Carrinho", "Conversion", "Linha completa", 150, 0.60, 0.022, 150, 0.018),
    ("Meta Ads", "Prospecção - Cozinha", "Conversion", "Panelas", 380, 0.95, 0.010, 190, 0.011),
    ("TikTok Ads", "Vídeo - Organizadores", "Video", "Organizadores", 220, 0.50, 0.012, 95, 0.009),
    ("Mercado Ads", "Produtos Patrocinados - Panelas", "Shopping", "Panelas", 280, 0.70, 0.028, 200, 0.020),
    ("Mercado Ads", "Produtos Patrocinados - Utilidades", "Shopping", "Utilidades", 180, 0.55, 0.033, 110, 0.022),
    ("Shopee Ads", "Busca - Organizadores", "Shopping", "Organizadores", 150, 0.35, 0.026, 75, 0.025),
    ("Shopee Ads", "Descoberta - Utilidades", "Display", "Utilidades", 100, 0.30, 0.016, 70, 0.015),
    ("Magalu Ads", "Patrocinados - Panelas", "Shopping", "Panelas", 120, 0.65, 0.019, 205, 0.017),
    ("Google Ads", "YouTube - Institucional", "Video", "Linha completa", 90, 0.40, 0.0035, 160, 0.006),
]

MARKETPLACES = {"Mercado Ads", "Shopee Ads", "Magalu Ads"}
CMV_SHARE = {"Panelas": 0.48, "Utilidades": 0.42, "Organizadores": 0.38, "Linha completa": 0.45}


def season(day: pd.Timestamp) -> tuple[float, float]:
    """Multiplicador de (investimento, demanda) do calendário de varejo brasileiro."""
    spend, demand = 1.0, 1.0
    m, d = day.month, day.day
    if m == 1:
        demand *= 0.85
    if m == 5 and 1 <= d <= 11:                         # Dia das Mães (11/05/2025)
        spend, demand = spend * 1.5, demand * 1.25
    if m == 8 and 1 <= d <= 10:                         # Dia dos Pais (10/08/2025)
        spend, demand = spend * 1.2, demand * 1.10
    if m == 11 and 17 <= d <= 30:                       # semana da Black Friday (28/11/2025)
        spend, demand = spend * 2.2, demand * 1.35
    if m == 12 and d <= 22:                             # Natal
        spend, demand = spend * 1.4, demand * 1.20
    if m == 12 and d > 26:
        demand *= 0.80
    return spend, demand


def generate() -> pd.DataFrame:
    rng = np.random.default_rng(SEED)
    days = pd.date_range("2025-01-01", "2025-12-31", freq="D")
    rows = []
    for plat, name, ctype, product, spend0, cpc0, cr0, ticket0, ctr0 in CAMPAIGNS:
        trend = np.linspace(0.9, 1.15, len(days))       # a loja cresce ao longo do ano
        for i, day in enumerate(days):
            s_mult, d_mult = season(day)
            weekend = day.day_of_week >= 5
            wk = (1.25 if plat in MARKETPLACES else 0.9) if weekend else 1.0
            spend = spend0 * s_mult * trend[i] * rng.lognormal(0, 0.12)
            cpc = cpc0 * (1.25 if day.month in (11, 12) else 1.0) * rng.lognormal(0, 0.08)
            clicks = max(1, int(spend / cpc))
            ctr = ctr0 * rng.lognormal(0, 0.10)
            cr = cr0 * d_mult * wk * rng.lognormal(0, 0.15)
            ticket = ticket0 * rng.lognormal(0, 0.10)

            # Evento 1: criativo cansado no TikTok (set-out): CTR e conversão caem até ROAS < 1.
            if name == "Vídeo - Organizadores" and day >= pd.Timestamp("2025-09-01"):
                fade = max(0.35, 1 - (day - pd.Timestamp("2025-09-01")).days / 60)
                ctr, cr = ctr * fade, cr * fade
            # Evento 2: pixel do Meta quebrado (12 a 18/08): conversões quase somem, gasto continua.
            if name == "Prospecção - Cozinha" and pd.Timestamp("2025-08-12") <= day <= pd.Timestamp("2025-08-18"):
                cr *= 0.05
            # Evento 3: concorrente agressivo no Google Shopping (a partir de 15/10): CPC +60%.
            if name == "Shopping - Utilidades" and day >= pd.Timestamp("2025-10-15"):
                clicks = max(1, int(clicks / 1.6))

            impressions = max(clicks, int(clicks / max(ctr, 0.001)))
            conversions = int(rng.poisson(clicks * min(cr, 0.5)))
            revenue = round(conversions * ticket, 2)
            new_share = 0.15 if "Marca" in name or "Remarketing" in name else 0.6
            rows.append({
                "data": day.strftime("%d/%m/%Y"),
                "plataforma": plat,
                "campanha": name,
                "tipo_de_campanha": ctype,
                "setor": "E-commerce",
                "pais": "Brasil",
                "produto": product,
                "impressoes": impressions,
                "cliques": clicks,
                "investimento": round(spend, 2),
                "conversoes": conversions,
                "receita": revenue,
                "cmv": round(revenue * CMV_SHARE[product], 2),
                "novos_clientes": int(rng.binomial(conversions, new_share)) if conversions else 0,
                "moeda": "BRL",
            })
    return pd.DataFrame(rows)


def main() -> None:
    df = generate()
    df.to_csv(OUT, sep=";", decimal=",", index=False, encoding="utf-8")
    roas = (df.groupby("plataforma")["receita"].sum() / df.groupby("plataforma")["investimento"].sum()).round(2)
    print(f"{len(df)} linhas gravadas em {OUT.name}")
    print("ROAS por plataforma no ano:\n" + roas.to_string())


if __name__ == "__main__":
    main()
