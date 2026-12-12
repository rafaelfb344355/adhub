"""Plataformas do workspace: nativas + cadastradas, apelidos e cores."""
from __future__ import annotations

from database.repositories import CampaignRepository, PlatformRepository
from services import platforms as cat


class Invalid(ValueError):
    pass


def resolver_for(workspace_id: int) -> cat.Resolver:
    return cat.Resolver(extra_aliases={a.alias: a.platform for a in PlatformRepository.aliases(workspace_id)},
                        custom_names=[c.name for c in PlatformRepository.custom(workspace_id)])


def known_names(workspace_id: int) -> list[str]:
    return [p.name for p in cat.BUILTIN] + [c.name for c in PlatformRepository.custom(workspace_id)]


def custom_categories(workspace_id: int) -> dict[str, str]:
    return {c.name: c.category for c in PlatformRepository.custom(workspace_id)}


def category(workspace_id: int, name: str) -> str:
    return cat.category_of(name, custom_categories(workspace_id))


def colors(workspace_id: int) -> dict[str, str]:
    """Cor por plataforma presente nos dados do workspace (independe do filtro)."""
    present = CampaignRepository.filter_options(workspace_id).get("platform", [])
    return cat.color_map(sorted(set(present) | {c.name for c in PlatformRepository.custom(workspace_id)}))


def catalog(workspace_id: int) -> dict:
    custom = PlatformRepository.custom(workspace_id)
    aliases = PlatformRepository.aliases(workspace_id)
    rows = [{"id": c.id, "name": c.name, "category": c.category,
             "aliases": [a.alias for a in aliases if a.platform == c.name]} for c in custom]
    return {"platforms": cat.catalog(rows), "categories": cat.CATEGORIES,
            "aliases": [{"id": a.id, "alias": a.alias, "platform": a.platform} for a in aliases],
            "colors": colors(workspace_id)}


def _clean_name(name: str) -> str:
    name = " ".join(str(name or "").split())[:60]
    if len(name) < 2:
        raise Invalid("Informe o nome da plataforma (2 a 60 caracteres).")
    return name


def add_custom(workspace_id: int, user_id: int | None, name: str, category: str) -> str:
    name = _clean_name(name)
    if category not in cat.CATEGORIES:
        raise Invalid("Categoria inválida.")
    existing = resolver_for(workspace_id)(name)
    if existing:
        raise Invalid(f"\"{name}\" já é reconhecida como {existing}.")
    PlatformRepository.add_custom(workspace_id, name, category, user_id)
    return name


def apply_mapping(workspace_id: int, user_id: int | None, mapping: dict) -> set[str]:
    """Aplica as escolhas do usuário para plataformas desconhecidas de uma importação.

    mapping: {valor_da_planilha: {"action": "new", "name", "category"} | {"action": "alias", "target"}
              | {"action": "ignore"}}. Devolve os valores a ignorar. Não faz commit: entra na
    mesma transação da importação."""
    if not isinstance(mapping, dict) or len(mapping) > 50:
        raise Invalid("Mapeamento de plataformas inválido.")
    ignored: set[str] = set()
    for raw, choice in mapping.items():
        raw = str(raw).strip()[:120]
        key = cat.normalize_token(raw)
        if not key or not isinstance(choice, dict):
            raise Invalid("Mapeamento de plataformas inválido.")
        action = choice.get("action")
        if action == "ignore":
            ignored.add(raw)
        elif action == "alias":
            target = str(choice.get("target") or "")
            if target not in known_names(workspace_id):
                raise Invalid(f"Plataforma de destino desconhecida: {target}.")
            PlatformRepository.add_alias(workspace_id, key, target, user_id)
        elif action == "new":
            name = _clean_name(choice.get("name") or raw)
            resolved = resolver_for(workspace_id)(name)
            if resolved:                                     # já existe com esse nome: vira apelido
                PlatformRepository.add_alias(workspace_id, key, resolved, user_id)
                continue
            category = choice.get("category") or "other"
            if category not in cat.CATEGORIES:
                raise Invalid("Categoria inválida.")
            PlatformRepository.add_custom(workspace_id, name, category, user_id)
            if cat.normalize_token(name) != key:
                PlatformRepository.add_alias(workspace_id, key, name, user_id)
        else:
            raise Invalid("Ação de mapeamento inválida.")
    return ignored
