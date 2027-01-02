"""Orquestra uma importação: dedupe -> tratamento -> arquivo original -> banco.
Tudo no workspace atual. A gravação é atômica: entram a base (dataset), as
campanhas e as métricas, ou nada."""
from __future__ import annotations

import hashlib
import threading
from pathlib import Path

from sqlalchemy import text

from database.connection import get_session
from database.models import Dataset
from database.repositories import AuditRepository, CampaignRepository, DatasetRepository
from services.data_processing import NOT_INFORMED, process_file
from services.times import iso_utc

SAMPLE_FILE = Path(__file__).resolve().parent.parent / "sample_data" / "global_ads_performance_dataset.csv"
# Base do botão "Carregar dados de demonstração": loja fictícia brasileira com sazonalidade e eventos
# plantados (gabarito em sample_data/GABARITO_DEMO.md). A base antiga continua sendo usada pelos testes.
DEMO_FILE = Path(__file__).resolve().parent.parent / "sample_data" / "demo_loja_brasil_2025.csv"

_LOCKS: dict[int, threading.Lock] = {}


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


class PeriodOverlap(Exception):
    """O arquivo repete dias que a mesma campanha já tem gravados: somar os dois dobraria os valores."""
    def __init__(self, info: dict):
        self.info = info
        super().__init__("Este período já tem dados da mesma plataforma e campanha.")


class ReplaceNotAllowed(Exception):
    """Parte do que seria substituído foi importada por outra pessoa."""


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


def _overlap(workspace_id: int, frame, skip_dataset: int | None):
    """Linhas gravadas do mesmo dia, plataforma e campanha das que estão chegando.

    Campanha é o nome mais as dimensões. Com nome, uma dimensão que só um dos arquivos informa não separa
    (o mesmo relatório exportado com e sem país); sem nome, só vale a igualdade completa."""
    dims = ["campaign_type", "industry", "country", "product"]
    stored = CampaignRepository.stored_rows(workspace_id, sorted(frame["platform"].unique()),
                                            frame["date"].min().date(), frame["date"].max().date())
    stored = stored[stored["dataset_id"] != skip_dataset]
    if stored.empty:
        return stored
    keys = ["day", "platform", "campaign_name"]
    left = stored.assign(day=stored["date"].astype(str))[["id", *keys, *dims]]
    right = frame.assign(day=frame["date"].dt.strftime("%Y-%m-%d"))[[*keys, *dims]].drop_duplicates()
    for df in (left, right):
        df[["campaign_name", *dims]] = df[["campaign_name", *dims]].astype(object).fillna("").replace(NOT_INFORMED, "")
        # Quais dimensões a linha informa. Sem nome contam todas: a vazia só é igual a outra vazia.
        informed = df[dims].ne("").to_numpy() | df[["campaign_name"]].eq("").to_numpy()
        df["informed"] = informed @ [1 << i for i in range(len(dims))]
    # Cada grupo cruza só pelas dimensões que os dois lados informam, com chave única à direita: o resultado nunca
    # passa do que já está gravado. Cruzar só por dia e nome multiplicava todos os produtos do dia entre si.
    same: set[int] = set()
    for old, rows in left.groupby("informed"):
        for new, arriving in right.groupby("informed"):
            on = [*keys, *(d for i, d in enumerate(dims) if int(old) & int(new) & (1 << i))]
            same.update(rows[["id", *on]].merge(arriving[on].drop_duplicates(), on=on)["id"])
    return stored[stored["id"].isin(same)]


def _overlap_info(workspace_id: int, rows) -> dict:
    main = rows["currency"].value_counts().index[0]
    files = [DatasetRepository.get(workspace_id, int(i)) for i in rows["dataset_id"].unique()]
    return {"rows": len(rows), "ad_spend": round(float(rows.loc[rows["currency"] == main, "ad_spend"].sum()), 2),
            "currency": main, "period_start": rows["date"].min().isoformat(), "period_end": rows["date"].max().isoformat(),
            "platforms": sorted(rows["platform"].unique()), "campaigns": int(rows["campaign_name"].nunique()),
            "files": [{"id": d.id, "filename": d.filename, "uploaded_by": d.uploaded_by} for d in files]}


def _delete_files(storage, paths) -> None:
    """Só depois do commit: se a gravação falhar, a base antiga continua com o arquivo dela."""
    for path in filter(None, paths):
        try:
            storage.delete(path)
        except Exception:
            pass


def _replace_rows(workspace_id: int, rows, filename: str) -> list:
    """Tira só as linhas repetidas; a importação antiga fica com o que sobrar e, vazia, é excluída.
    Devolve os arquivos das excluídas, para apagar depois do commit."""
    unused = []
    CampaignRepository.delete_rows(workspace_id, [int(i) for i in rows["id"]])
    for dataset_id, count in rows["dataset_id"].value_counts().items():
        ds = DatasetRepository.get(workspace_id, int(dataset_id))
        left, start, end = CampaignRepository.dataset_extent(workspace_id, ds.id)
        if not left:
            unused.append(ds.storage_path)
            DatasetRepository.delete(workspace_id, ds.id)
            continue
        ds.rows_imported, ds.period_start, ds.period_end = left, start, end
        report = dict(ds.report_json or {})
        report["warnings"] = [*report.get("warnings", []), f"{count} linhas desta importação foram substituídas "
                                                           f"depois pelo arquivo {filename}."]
        ds.report_json = report
    return unused


def import_file(*, workspace_id: int, **kwargs) -> Dataset:
    """Importa um arquivo (argumentos em _import_file). Uma importação por vez em cada workspace: dois envios
    juntos do mesmo arquivo passariam os dois pela checagem de repetido e dobrariam os totais."""
    with _LOCKS.setdefault(workspace_id, threading.Lock()):
        session = get_session()
        if session.get_bind().dialect.name == "postgresql":          # vários processos
            session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": 8_000_000 + workspace_id})
        return _import_file(workspace_id=workspace_id, **kwargs)


def _import_file(*, workspace_id: int, user_id: int | None, raw: bytes, filename: str, storage,
                currency: str | None = None, replace: bool = False, is_demo: bool = False,
                platform_map: dict | None = None, file_platform: str | None = None,
                overlap: str | None = None, may_replace=lambda uploaded_by: True) -> Dataset:
    """overlap: o que fazer com dias que a mesma campanha já tem: None pergunta (PeriodOverlap),
    "replace" troca só essas linhas, "keep" soma."""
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
        repeated = _overlap(workspace_id, frame, existing.id if existing else None) if len(frame) else frame
        if len(repeated):
            info = _overlap_info(workspace_id, repeated)
            info["can_replace"] = all(may_replace(f.pop("uploaded_by")) for f in info["files"])
            if overlap not in ("replace", "keep"):
                raise PeriodOverlap(info)
            if overlap == "replace" and not info["can_replace"]:
                raise ReplaceNotAllowed()
            report.warnings.append(f"{info['rows']} linhas que já estavam gravadas foram substituídas pelas deste arquivo."
                                   if overlap == "replace" else
                                   f"{info['rows']} linhas repetem dias que a mesma campanha já tinha; os valores foram somados.")
    except Exception:
        session.rollback()          # mapeamento só vale junto com a importação
        raise
    stored = storage.save(workspace_id, filename, raw)
    unused = []
    try:
        if existing and replace:
            unused.append(existing.storage_path)
            DatasetRepository.delete(workspace_id, existing.id)
            report.warnings.append(f"Substituiu a importação anterior do mesmo arquivo (#{existing.id}).")
        if overlap == "replace" and len(repeated):
            unused += _replace_rows(workspace_id, repeated, filename)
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
    _delete_files(storage, unused)
    AuditRepository.log("import", workspace_id, user_id,
                        detail=f"#{ds.id} {filename[:80]} {report.status} {report.rows_imported} linhas")
    return ds


def import_demo(*, workspace_id: int, user_id: int | None, storage) -> Dataset:
    return import_file(workspace_id=workspace_id, user_id=user_id, raw=DEMO_FILE.read_bytes(),
                       filename=DEMO_FILE.name, storage=storage, is_demo=True, overlap="keep")


def delete_import(*, workspace_id: int, user_id: int | None, dataset_id: int, storage) -> bool:
    session = get_session()
    ds = DatasetRepository.delete(workspace_id, dataset_id)
    if ds is None:
        return False
    path = ds.storage_path
    session.commit()
    _delete_files(storage, [path])
    AuditRepository.log("import_deleted", workspace_id, user_id, detail=f"#{dataset_id}")
    return True
