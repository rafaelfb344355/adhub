"""FilterSpec: o mesmo objeto de filtros é usado pelo dashboard, detalhamento,
comparativo e (Fase 5) pelo agente de IA, garantindo números consistentes."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date

DIMENSION_FIELDS = ("platform", "campaign_type", "country", "industry")
MAX_VALUES = 50
MAX_LEN = 120


class FilterError(ValueError):
    pass


def _parse_date(value: str | None, label: str) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise FilterError(f"Data inválida em '{label}': use AAAA-MM-DD.") from exc


@dataclass(frozen=True)
class FilterSpec:
    start: date | None = None
    end: date | None = None
    platform: tuple[str, ...] = field(default_factory=tuple)
    campaign_type: tuple[str, ...] = field(default_factory=tuple)
    country: tuple[str, ...] = field(default_factory=tuple)
    industry: tuple[str, ...] = field(default_factory=tuple)

    @classmethod
    def from_args(cls, args) -> "FilterSpec":
        """Aceita ?platform=A&platform=B. A vírgula faz parte do nome ("Busca, marca") e não separa valores.
        Valida tamanho e datas."""
        values = {}
        for f in DIMENSION_FIELDS:
            raw = args.getlist(f) if hasattr(args, "getlist") else ([args[f]] if args.get(f) else [])
            items = [v.strip() for v in raw if v.strip()]
            if len(items) > MAX_VALUES or any(len(v) > MAX_LEN for v in items):
                raise FilterError(f"Filtro '{f}' inválido.")
            values[f] = tuple(dict.fromkeys(items))
        start, end = _parse_date(args.get("start"), "início"), _parse_date(args.get("end"), "fim")
        if start and end and start > end:
            raise FilterError("A data inicial é posterior à data final.")
        return cls(start=start, end=end, **values)

    def with_period(self, start: date | None, end: date | None) -> "FilterSpec":
        return FilterSpec(start, end, self.platform, self.campaign_type, self.country, self.industry)

    def days(self) -> int | None:
        """Tamanho do período escolhido; None quando falta o início ou o fim."""
        return (self.end - self.start).days + 1 if self.start and self.end else None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["start"] = self.start.isoformat() if self.start else None
        d["end"] = self.end.isoformat() if self.end else None
        d.update({f: list(getattr(self, f)) for f in DIMENSION_FIELDS})
        return d

    def is_empty(self) -> bool:
        return not (self.start or self.end or any(getattr(self, f) for f in DIMENSION_FIELDS))
