"""Orquestra os modelos: carrega o recorte (mesmos filtros do dashboard), roda o
modelo e guarda o resultado em model_results. A mesma combinação de dados +
filtros + parâmetros devolve o resultado salvo, sem retreinar."""
from __future__ import annotations

import hashlib
import json
import time

from database.repositories import ModelResultRepository
from machine_learning import (anomaly_detection, budget_optimizer, classification, clustering, daily_forecast, forecasting,
                              trend_detection)
from services import variance
from services.dashboard_service import load_context
from services.filters import FilterSpec
from services.segments import DimensionError, add_campaign_key

MODEL_VERSION = "10"  # mudar ao alterar a lógica de um modelo invalida o cache
CLUSTER_ENTITIES = {
    "campaign": "Campanhas",
    "country_industry": "País × setor",
    "platform_type": "Plataforma × tipo de campanha",
}


def _params_hash(spec: FilterSpec, **params) -> str:
    raw = json.dumps({"v": MODEL_VERSION, "f": spec.to_dict(), **params}, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


MAX_ANOMALY_CAMPAIGNS = 60   # o detector roda uma vez por campanha: com centenas delas, a avaliação levaria muitos segundos a mais


def _run(workspace_id: int, model_type: str, spec: FilterSpec, compute, **params) -> dict:
    fp = ModelResultRepository.fingerprint(workspace_id)
    ph = _params_hash(spec, **params)
    cached = ModelResultRepository.get(workspace_id, model_type, ph, fp)
    if cached is not None:
        return {**cached.payload_json, "cached": True}
    ctx = load_context(workspace_id, spec)
    meta = {"currency": ctx["currency"], "currency_assumed": ctx["currency_assumed"], "is_demo": ctx["is_demo"]}
    if ctx["frame"].empty:
        return {"status": "empty", "meta": meta, "message": "Sem dados para os filtros escolhidos.", "cached": False}
    start = time.perf_counter()
    result = compute(ctx["frame"])
    ms = int((time.perf_counter() - start) * 1000)
    payload = {**result, "meta": meta, "computed_ms": ms}
    ModelResultRepository.save(workspace_id, model_type, ph, fp, payload, ms)
    return {**payload, "cached": False}


def forecast(workspace_id: int, spec: FilterSpec) -> dict:
    return _run(workspace_id, "forecast", spec, forecasting.forecast)


def forecast_daily(workspace_id: int, spec: FilterSpec, horizon: int) -> dict:
    """Previsão diária multi-horizonte. Cada novo treino fica registrado em forecast_runs."""
    from database.repositories import ForecastRunRepository
    if horizon not in daily_forecast.HORIZONS:
        raise DimensionError("Horizonte inválido. Use 7, 15, 30, 60 ou 90 dias.")

    def compute(df):
        currency = str(df["currency"].iloc[0]) if "currency" in df and len(df) else ""
        result = daily_forecast.forecast(df, horizon, currency)
        if result.get("status") == "ok":
            ForecastRunRepository.record(workspace_id, horizon, result, spec.to_dict())
        return result
    return _run(workspace_id, "forecast_daily", spec, compute, horizon=horizon)


def anomalies(workspace_id: int, spec: FilterSpec, by: str = "auto") -> dict:
    """by=auto: por plataforma; com UMA plataforma no filtro, desce para as campanhas dela.
    Assim um problema de uma campanha só (ex.: pixel quebrado) não fica diluído no total da plataforma."""
    if by not in ("auto", "platform", "campaign", "none"):
        raise DimensionError("Use by=auto, by=platform, by=campaign ou by=none.")
    if by == "auto":
        by = "campaign" if len(spec.platform) == 1 else "platform"

    def compute(df):
        if by == "campaign":
            df, _ = add_campaign_key(df)
            return anomaly_detection.detect(df, "campaign", MAX_ANOMALY_CAMPAIGNS)
        return anomaly_detection.detect(df, None if by == "none" else "platform")
    return {**_run(workspace_id, "anomalies", spec, compute, by=by), "scope_by": by}


def classify(workspace_id: int, spec: FilterSpec) -> dict:
    def compute(df):
        df, rule = add_campaign_key(df)
        return {**classification.classify(df, "campaign", spec.days()), "campaign_rule": rule}
    return _run(workspace_id, "classification", spec, compute)


def fatigue(workspace_id: int, spec: FilterSpec) -> dict:
    """Campanhas com piora gradual (criativo cansado, página pior, leilão mais caro)."""
    return _run(workspace_id, "fatigue", spec, lambda df: trend_detection.detect(add_campaign_key(df)[0], "campaign"))


def budget_plan(workspace_id: int, spec: FilterSpec) -> dict:
    """Redistribuição da mesma verba entre campanhas, pelo retorno marginal estimado.

    O início do filtro não vale aqui: o plano divide a verba das últimas 4 semanas, mas aprende com até 180 dias. Com
    "Últimos 30 dias" faltaria histórico e a tela trocaria o plano por uma conta simples, que não foi testada."""
    return _run(workspace_id, "budget_plan", spec.with_period(None, spec.end), lambda df: budget_optimizer.recommend(add_campaign_key(df)[0], "campaign"))


def roas_drivers(workspace_id: int, spec: FilterSpec) -> dict:
    """O que explica a variação mensal do ROAS. Era quase metade do tempo de resposta do agente (22 decomposições por pergunta)."""
    return _run(workspace_id, "roas_drivers", spec, lambda df: {"status": "ok", "months": variance.monthly_drivers(df, top=2)})


def clusters(workspace_id: int, spec: FilterSpec, entity: str = "campaign") -> dict:
    if entity not in CLUSTER_ENTITIES:
        raise DimensionError(f"Entidade inválida: {entity}. Use: {', '.join(CLUSTER_ENTITIES)}.")

    def compute(df):
        rule = None
        if entity == "campaign":
            df, rule = add_campaign_key(df)
            key = "campaign"
        elif entity == "country_industry":
            df = df.assign(seg=df["country"] + " × " + df["industry"]); key = "seg"
        else:
            df = df.assign(seg=df["platform"] + " × " + df["campaign_type"]); key = "seg"
        return {**clustering.cluster(df, key), "entity": entity, "entity_label": CLUSTER_ENTITIES[entity],
                "campaign_rule": rule}
    return _run(workspace_id, "clustering", spec, compute, entity=entity)
