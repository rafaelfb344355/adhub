"""Data e hora para a API, sempre com o fuso escrito."""
from datetime import timezone


def iso_utc(dt) -> str | None:
    """O SQLite devolve a data sem fuso; sem o +00:00 o navegador a leria como hora local (3 horas adiantada no Brasil)."""
    if dt is None:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).isoformat()
