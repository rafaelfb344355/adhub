"""Orquestra uma importação: dedupe -> tratamento -> arquivo original -> banco.
Tudo no workspace atual. A gravação é atômica: entram a base (dataset), as
campanhas e as métricas, ou nada."""
from __future__ import annotations

import hashlib
from pathlib import Path

from database.connection import get_session
from database.models import Dataset
from database.repositories import AuditRepository, CampaignRepository, DatasetRepository
from services.data_processing import process_file
from services.times import iso_utc

SAMPLE_FILE = Path(__file__).resolve().parent.parent / "sample_data" / "global_ads_performance_dataset.csv"
# Base do botão "Carregar dados de demonstração": loja fictícia brasileira com sazonalidade e eventos
# plantados (gabarito em sample_data/GABARITO_DEMO.md). A base antiga continua sendo usada pelos testes.
DEMO_FILE = Path(__file__).resolve().parent.parent / "sample_data" / "demo_loja_brasil_2025.csv"


class NeedsPlatformMapping(Exception):
    """A planilha tem plataformas que o workspace não conhece: o usuário decide antes de gravar."""
    def __init__(self, unknown: list[dict]):
        self.unknown = unknown
        super().__init__("Há plataformas não reconhecidas no arquivo.")


class NeedsFilePlatform(Exception):
    """Relatório de uma plataforma só, sem a coluna de plataforma: falta o usuário dizer qual é."""
    def __init__(self, report):
        self.rows = report.rows_total
        super().__init__(report.errors[0])


class DuplicateImport(Exception):
    def __init__(self, existing: Dataset):
        self.existing = existing
        super().__init__("Este arquivo já foi importado neste workspace.")


def dataset_to_dict(d: Dataset, with_report: bool = False) -> dict:
    out = {
        "id": d.id, "filename": d.filename, "file_format": d.file_format, "status": d.status,
        "rows_total": d.rows_total, "rows_imported": d.rows_imported, "rows_dropped": d.rows_dropped,
        "currency": d.currency, "currency_assumed": d.currency_assumed, "is_demo": d.is_demo,
        "period_start": d.period_start.isoformat() if d.period_start else None,
        "period_end": d.period_end.isoformat() if d.period_end else None,
        "created_at": iso_utc(d.created_at),
        "file_size": (d.report_json or {}).get("file_size"),
        "uploaded_by": d.uploaded_by, "uploaded_by_name": d.uploader.name if d.uploader else None,
    }
    if with_report:
        out["report"] = d.report_json
    return out


batch_to_dict = dataset_to_dict   # nome antigo, mantido para compatibilidade


def import_file(*, workspace_id: int, user_id: int | None, raw: bytes, filename: str, storage,
                currency: str | None = None, replace: bool = False, is_demo: bool = False,
                platform_map: dict | None = None, file_platform: str | None = None) -> Dataset:
    sha = hashlib.sha256(raw).hexdigest()
    existing = DatasetRepository.find_active_by_hash(workspace_id, sha)
    if existing and not replace:
        raise DuplicateImport(existing)

    from services import platform_service
    from services.currency import base_currency
    session = get_session()
    try:
        ignored = platform_service.apply_mapping(workspace_id, user_id, platform_map) if platform_map else set()
        session.flush()
        frame, report = process_file(raw, filename, currency_override=currency,
                                     resolver=platform_service.resolver_for(workspace_id), ignore_platforms=ignored,
                                     default_currency=base_currency(workspace_id), file_platform=file_platform)
        if report.missing_required == ["platform"]:
            raise NeedsFilePlatform(report)
        if report.unknown_platforms:
            raise NeedsPlatformMapping(report.unknown_platforms)
    except Exception:
        session.rollback()          # mapeamento só vale junto com a importação
        raise
    stored = storage.save(workspace_id, filename, raw)
    try:
        if existing and replace:
            DatasetRepository.delete(workspace_id, existing.id)
            report.warnings.append(f"Substituiu a importação anterior do mesmo arquivo (#{existing.id}).")
        ds = DatasetRepository.create(
            workspace_id, uploaded_by=user_id, filename=filename[:255], file_format=report.file_format,
            file_sha256=sha, storage_path=stored, status=report.status, rows_total=report.rows_total,
            rows_imported=report.rows_imported, rows_dropped=report.rows_dropped,
            currency=report.currency, currency_assumed=report.currency_assumed, is_demo=is_demo,
            period_start=frame["date"].min().date() if len(frame) else None,
            period_end=frame["date"].max().date() if len(frame) else None,
            report_json=report.to_dict())
        if len(frame):
            CampaignRepository.bulk_insert(workspace_id, ds.id, frame)
        session.commit()
    except Exception:
        session.rollback()
        storage.delete(stored)
        raise
    AuditRepository.log("import", workspace_id, user_id,
                        detail=f"#{ds.id} {filename[:80]} {report.status} {report.rows_imported} linhas")
    return ds


def import_demo(*, workspace_id: int, user_id: int | None, storage) -> Dataset:
    return import_file(workspace_id=workspace_id, user_id=user_id, raw=DEMO_FILE.read_bytes(),
                       filename=DEMO_FILE.name, storage=storage, is_demo=True)


def delete_import(*, workspace_id: int, user_id: int | None, dataset_id: int, storage) -> bool:
    session = get_session()
    ds = DatasetRepository.delete(workspace_id, dataset_id)
    if ds is None:
        return False
    path = ds.storage_path
    session.commit()
    if path:
        try:
            storage.delete(path)
        except Exception:
            pass
    AuditRepository.log("import_deleted", workspace_id, user_id, detail=f"#{dataset_id}")
    return True
