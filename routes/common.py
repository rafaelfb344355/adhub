"""Utilidades compartilhadas pelas rotas da API."""
from flask import request

MAX_PER_PAGE = 100


def page_args(default_per_page: int = 20) -> tuple[int, int]:
    """?page=1&per_page=20 validados (página >= 1; até 100 itens)."""
    try:
        page = max(1, int(request.args.get("page", 1)))
    except (TypeError, ValueError):
        page = 1
    try:
        per_page = min(MAX_PER_PAGE, max(1, int(request.args.get("per_page", default_per_page))))
    except (TypeError, ValueError):
        per_page = default_per_page
    return page, per_page


def page_meta(page: int, per_page: int, total: int) -> dict:
    return {"page": page, "per_page": per_page, "total": total, "pages": max(1, -(-total // per_page))}
