import hashlib
import json

from flask import Blueprint, current_app, g, jsonify, request

from database.repositories import DatasetRepository
from extensions import limiter
from security.workspaces import can_delete_dataset, can_import, workspace_required
from services.data_processing import KNOWN_CURRENCIES, SUPPORTED_EXTENSIONS
from routes.common import page_args, page_meta
from services import platform_service
from services.import_service import (DuplicateImport, NeedsFilePlatform, NeedsPlatformMapping, PeriodOverlap,
                                     ReplaceNotAllowed, dataset_to_dict, delete_import, import_demo, import_file)
from services.platform_service import Invalid as PlatformInvalid
from services.platforms import CATEGORIES

bp = Blueprint("imports", __name__, url_prefix="/api/imports")
CURRENCIES = {"", *KNOWN_CURRENCIES}


def _storage():
    return current_app.extensions["adhub_storage"]


def _with_perms(d) -> dict:
    out = dataset_to_dict(d)
    out["can_delete"] = can_delete_dataset(g.access, d.uploaded_by)
    return out


@bp.get("")
@workspace_required
def list_imports():
    page, per_page = page_args(50)
    items = DatasetRepository.list(g.access.id, limit=per_page, offset=(page - 1) * per_page)
    return jsonify(imports=[_with_perms(d) for d in items],
                   pagination=page_meta(page, per_page, DatasetRepository.count(g.access.id)))


@bp.get("/<int:dataset_id>")
@workspace_required
def get_import(dataset_id):
    d = DatasetRepository.get(g.access.id, dataset_id)
    if d is None:
        return jsonify(error="Importação não encontrada."), 404
    return jsonify({**dataset_to_dict(d, with_report=True), "can_delete": can_delete_dataset(g.access, d.uploaded_by)})


@bp.post("")
@workspace_required
@limiter.limit("30 per hour")
def upload():
    if not can_import(g.access):
        return jsonify(error="Seu papel neste workspace não permite importar."), 403
    file = request.files.get("file")
    if file is None or not file.filename:
        return jsonify(error="Selecione um arquivo para enviar."), 400
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in SUPPORTED_EXTENSIONS:
        return jsonify(error="Formato não suportado. Use CSV, TSV, TXT, XLSX ou JSON."), 400
    currency = (request.form.get("currency") or "").strip().upper()
    if currency not in CURRENCIES:
        return jsonify(error="Moeda inválida."), 400
    raw = file.read()
    replace = request.form.get("replace") == "true"
    if replace:  # substituir apaga a base anterior: exige a mesma permissão de excluir
        existing = DatasetRepository.find_active_by_hash(g.access.id, hashlib.sha256(raw).hexdigest())
        if existing is not None and not can_delete_dataset(g.access, existing.uploaded_by):
            return jsonify(error="Só quem importou esta base ou um administrador do workspace pode substituí-la."), 403
    platform_map = None
    if request.form.get("platform_map"):
        try:
            platform_map = json.loads(request.form["platform_map"])
        except ValueError:
            return jsonify(error="Mapeamento de plataformas inválido."), 400
    try:
        d = import_file(workspace_id=g.access.id, user_id=g.user.id, raw=raw, filename=file.filename,
                        storage=_storage(), currency=currency or None, replace=replace, platform_map=platform_map,
                        file_platform=" ".join(request.form.get("platform", "").split())[:60] or None,
                        overlap=request.form.get("overlap"),
                        may_replace=lambda uploaded_by: can_delete_dataset(g.access, uploaded_by))
    except NeedsFilePlatform as need:
        return jsonify(code="file_platform_required", rows=need.rows, error=str(need),
                       platforms=platform_service.known_names(g.access.id), categories=CATEGORIES), 422
    except NeedsPlatformMapping as need:
        return jsonify(code="platform_mapping_required", unknown=need.unknown,
                       error="O arquivo tem plataformas que este workspace ainda não conhece.",
                       platforms=platform_service.known_names(g.access.id), categories=CATEGORIES), 422
    except PeriodOverlap as again:
        return jsonify(code="period_overlap", error=str(again), **again.info), 409
    except ReplaceNotAllowed:
        return jsonify(error="Parte destes dados foi importada por outra pessoa. Só quem importou ou um administrador "
                             "do workspace pode substituí-los."), 403
    except PlatformInvalid as exc:
        return jsonify(error=str(exc)), 400
    except DuplicateImport as dup:
        return jsonify(error="Este arquivo já foi importado neste workspace.", duplicate_of=dataset_to_dict(dup.existing)), 409
    return jsonify(dataset_to_dict(d, with_report=True)), (201 if d.rows_imported else 422)


@bp.post("/demo")
@workspace_required
def load_demo():
    if not can_import(g.access):
        return jsonify(error="Seu papel neste workspace não permite importar."), 403
    try:
        d = import_demo(workspace_id=g.access.id, user_id=g.user.id, storage=_storage())
    except DuplicateImport as dup:
        return jsonify(error="Os dados de demonstração já estão carregados neste workspace.",
                       duplicate_of=dataset_to_dict(dup.existing)), 409
    return jsonify(dataset_to_dict(d, with_report=True)), 201


@bp.delete("/<int:dataset_id>")
@workspace_required
def remove(dataset_id):
    d = DatasetRepository.get(g.access.id, dataset_id)
    if d is None:
        return jsonify(error="Importação não encontrada."), 404
    if not can_delete_dataset(g.access, d.uploaded_by):
        return jsonify(error="Só quem importou esta base ou um administrador do workspace pode excluí-la."), 403
    delete_import(workspace_id=g.access.id, user_id=g.user.id, dataset_id=dataset_id, storage=_storage())
    return jsonify(deleted=dataset_id)
