from flask import Blueprint, g, jsonify, request

from security.workspaces import workspace_required
from services import comparison_service, details_service
from services.filters import FilterError, FilterSpec
from services.segments import DimensionError

bp = Blueprint("analytics", __name__, url_prefix="/api/analytics")
MAX_VALUE_LEN = 300


def _spec():
    return FilterSpec.from_args(request.args)


@bp.errorhandler(FilterError)
@bp.errorhandler(DimensionError)
def _bad(exc):
    return jsonify(error=str(exc)), 400


@bp.get("/breakdown")
@workspace_required
def breakdown():
    group_by = [d.strip() for d in request.args.get("group_by", "platform").split(",") if d.strip()]
    return jsonify(details_service.breakdown(g.access.id, _spec(), group_by))


@bp.get("/entities")
@workspace_required
def entities():
    return jsonify(comparison_service.entities(g.access.id, _spec(),
                                               request.args.get("dimension", "platform")))


@bp.get("/compare")
@workspace_required
def compare():
    a, b = request.args.get("a", ""), request.args.get("b", "")
    if len(a) > MAX_VALUE_LEN or len(b) > MAX_VALUE_LEN:
        return jsonify(error="Valor de comparação muito longo."), 400
    try:
        result = comparison_service.compare(g.access.id, _spec(),
                                            request.args.get("dimension", "platform"), a, b)
    except LookupError as exc:
        return jsonify(error=str(exc)), 404
    return jsonify(result)
