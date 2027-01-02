"""Mede se os modelos do AdHub encontram os eventos plantados na base de demonstração.

Base: sample_data/demo_loja_brasil_2025.csv (gerada por scripts/gerar_dados_demo.py).
Gabarito: sample_data/GABARITO_DEMO.md.

Saída: uma tabela em Markdown, pronta para o capítulo de resultados do TCC.
Uso: python scripts/avaliar_gabarito.py
"""
from __future__ import annotations

import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
warnings.filterwarnings("ignore")

import pandas as pd  # noqa: E402

from machine_learning.anomaly_detection import detect  # noqa: E402
from machine_learning.classification import classify  # noqa: E402
from machine_learning.trend_detection import by_scope, detect as detect_fatigue  # noqa: E402
from services.data_processing import process_file  # noqa: E402

# (evento, campanha, métricas que denunciam o evento, início, fim, classe esperada na classificação)
EVENTS = [
    ("Pixel do Meta quebrado", "Prospecção - Cozinha", {"cpa", "roas", "revenue"}, "2025-08-12", "2025-08-18", None),
    ("CPC +60% no Google Shopping", "Shopping - Utilidades", {"cpa", "roas"}, "2025-10-15", "2025-11-14", "Otimizar"),
    ("Criativo cansado no TikTok", "Vídeo - Organizadores", {"cpa", "ctr", "roas", "revenue"}, "2025-09-01", "2025-12-31", "Pausar"),
]


def overlaps(alert: dict, start: str, end: str) -> bool:
    return alert["period"]["start"] <= end and alert["period"]["end"] >= start


def main() -> None:
    raw = (ROOT / "sample_data" / "demo_loja_brasil_2025.csv").read_bytes()
    df, _ = process_file(raw, "demo_loja_brasil_2025.csv")
    df["campaign"] = df["campaign_name"]

    anomalies = detect(df, by="campaign_name")
    negatives = [a for a in anomalies["alerts"] if a["is_negative"]]
    fatigue = {i["scope"]: i for i in by_scope(detect_fatigue(df)["items"])}
    labels = {r["campaign"]: r["class"] for r in classify(df, "campaign")["rows"]}

    print("| Evento plantado | Campanha | Anomalia negativa detectada? | Desgaste detectado? | Classe esperada | Classe obtida |")
    print("| --- | --- | --- | --- | --- | --- |")
    hits = either = 0
    planted = []                       # alertas negativos que são de problema plantado
    for name, campaign, metrics, start, end, expected in EVENTS:
        found = [a for a in negatives if a["scope"] == campaign and a["metric"] in metrics and overlaps(a, start, end)]
        worn = fatigue.get(campaign)
        hits += bool(found)
        planted += found
        either += bool(found or worn)
        worn_text = f"{worn['metric_label']}, início estimado em {worn['since']}, aviso em {worn['detected']}" if worn else "não"
        found.sort(key=lambda a: (a["period"]["start"], a["metric"]))
        detail = ", ".join(f"{a['metric_label']} ({a['period']['label']})" for a in found) or "não"
        print(f"| {name} | {campaign} | {detail} | {worn_text} | {expected or '-'} | {labels.get(campaign, '-')} |")

    seasonal = sum(1 for a in anomalies["alerts"] if a.get("calendar_event"))
    print()
    print(f"Detector ({anomalies['granularity']}): {hits} de {len(EVENTS)} eventos plantados encontrados (com o modelo de desgaste: {either} de {len(EVENTS)}); "
          f"{anomalies['counts']['total']} alertas no total, {anomalies['counts']['negative']} negativos, "
          f"{seasonal} altas de receita ou investimento em datas fortes do varejo.")
    print(f"Alertas negativos que são de problema plantado: {len(planted)} de {len(negatives)}. "
          f"Os outros {len(negatives) - len(planted)} não correspondem a nenhum problema plantado.")
    print("Ressalva: é a mesma base usada para corrigir o detector, não uma base nova.")


if __name__ == "__main__":
    main()
