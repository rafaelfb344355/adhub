"""Catálogo de plataformas de anúncio.

Plataformas nativas ficam aqui no código (nome, categoria, apelidos e cor).
Cada workspace pode cadastrar plataformas próprias e apelidos extras (tabelas
custom_platforms e platform_aliases), sem mudar o código.

Cores: as oito primeiras seguem a paleta categórica validada para o fundo escuro
(#171722). Plataformas sem cor fixa recebem, por workspace, as cores livres em
ordem estável (nome), nunca pela posição no gráfico. Com mais de 5 plataformas,
os gráficos mostram as maiores e agrupam o resto em "Outras".
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

CATEGORIES = {
    "search_social": "Busca e redes sociais",
    "video": "Vídeo",
    "retail": "Retail media (marketplaces)",
    "audio": "Áudio",
    "other": "Outra",
}

# Paleta categórica (modo escuro): 3:1 ou mais no fundo #171722 e cores separadas também para quem não
# distingue vermelho e verde (distância OKLab mínima de 14,9 entre duas cores): azul, laranja, aqua, amarelo, magenta, verde, violeta, vermelho
PALETTE = ["#1D66EE", "#F46904", "#45BBA4", "#FCC233", "#B2458F", "#B9ECD1", "#7E9DFE", "#BB350C"]
OTHER_COLOR = "#646477"
MAX_SERIES = 5   # séries por gráfico antes de agrupar em "Outras"


@dataclass(frozen=True)
class Platform:
    name: str
    category: str
    aliases: tuple[str, ...]
    color: str | None = None


BUILTIN: tuple[Platform, ...] = (
    Platform("Google Ads", "search_social", ("google", "google_ads", "adwords", "google_adwords", "gads",
                                            "google_search", "google_display", "google_shopping", "performance_max"),
             "#1D66EE"),
    Platform("Meta Ads", "search_social", ("meta", "meta_ads", "facebook", "facebook_ads", "fb", "fb_ads", "instagram",
                                          "instagram_ads", "ig", "insta", "meta_facebook", "facebook_instagram",
                                          "audience_network", "messenger"), "#F46904"),
    Platform("TikTok Ads", "search_social", ("tiktok", "tiktok_ads", "tik_tok", "tik_tok_ads", "tt",
                                            "tiktok_for_business"), "#B2458F"),
    Platform("LinkedIn Ads", "search_social", ("linkedin", "linkedin_ads", "linkedin_campaign_manager"), "#45BBA4"),
    Platform("Microsoft Advertising", "search_social", ("microsoft", "microsoft_ads", "microsoft_advertising", "bing",
                                                        "bing_ads", "msads", "ms_ads"), "#FCC233"),
    Platform("Amazon Ads", "retail", ("amazon", "amazon_ads", "amazon_advertising", "amazon_sponsored"), "#B9ECD1"),
    Platform("Mercado Ads", "retail", ("mercado_ads", "mercado_livre", "mercadolivre", "mercado_livre_ads",
                                      "mercadolibre", "meli", "mercado_libre"), "#7E9DFE"),
    Platform("YouTube Ads", "video", ("youtube", "youtube_ads", "yt_ads"), "#BB350C"),
    Platform("Shopee Ads", "retail", ("shopee", "shopee_ads")),
    Platform("Magalu Ads", "retail", ("magalu", "magalu_ads", "magazine_luiza", "magazineluiza")),
    Platform("Pinterest Ads", "search_social", ("pinterest", "pinterest_ads")),
    Platform("Kwai Ads", "video", ("kwai", "kwai_ads", "kwai_for_business")),
    Platform("iFood Ads", "retail", ("ifood", "ifood_ads")),
    Platform("Spotify Ads", "audio", ("spotify", "spotify_ads", "spotify_ad_studio")),
)
BUILTIN_BY_NAME = {p.name: p for p in BUILTIN}


def normalize_token(value) -> str:
    t = unicodedata.normalize("NFKD", str(value)).encode("ascii", "ignore").decode().lower().strip()
    return re.sub(r"[^a-z0-9]+", "_", t).strip("_")


BUILTIN_ALIASES: dict[str, str] = {}
for _p in BUILTIN:
    BUILTIN_ALIASES[normalize_token(_p.name)] = _p.name
    for _a in _p.aliases:
        BUILTIN_ALIASES[_a] = _p.name


_ORGANIC = re.compile(r"(^|_)organic[oa]?s?(_|$)")


class Resolver:
    """Traduz o texto da coluna plataforma para o nome canônico (nativas + do workspace)."""

    def __init__(self, extra_aliases: dict[str, str] | None = None, custom_names: list[str] | None = None):
        self.aliases = dict(BUILTIN_ALIASES)
        for name in custom_names or []:
            self.aliases[normalize_token(name)] = name
        for alias, name in (extra_aliases or {}).items():
            self.aliases[normalize_token(alias)] = name
        # prefixos longos primeiro: "google_ads_search" casa com "google_ads"
        self._prefixes = sorted(((a, n) for a, n in self.aliases.items() if len(a) > 3), key=lambda t: -len(t[0]))

    def __call__(self, value) -> str | None:
        key = normalize_token(value)
        if not key:
            return None
        if key in self.aliases:
            return self.aliases[key]
        if _ORGANIC.search(key):            # "Google Orgânico" não é anúncio: quem importa decide
            return None
        for alias, name in self._prefixes:
            # ex.: "facebook_feed", "google_ads_search", "facebookads". "amazonas_fm" não é Amazon.
            if key.startswith(alias) and re.match(r"(ads?)?(_|$)", key[len(alias):]):
                return name
        return None


def category_of(name: str, custom: dict[str, str] | None = None) -> str:
    if name in BUILTIN_BY_NAME:
        return BUILTIN_BY_NAME[name].category
    return (custom or {}).get(name, "other")


def color_map(names: list[str]) -> dict[str, str]:
    """Cor estável por plataforma: fixa para as nativas com cor; as demais pegam as cores livres
    em ordem alfabética. Depende só do conjunto de plataformas do workspace, não do filtro."""
    out = {n: BUILTIN_BY_NAME[n].color for n in names if n in BUILTIN_BY_NAME and BUILTIN_BY_NAME[n].color}
    free = [c for c in PALETTE if c not in out.values()]
    for n in sorted(x for x in names if x not in out):
        out[n] = free.pop(0) if free else OTHER_COLOR
    return out


def catalog(custom_rows: list[dict] | None = None) -> list[dict]:
    items = [{"name": p.name, "category": p.category, "category_label": CATEGORIES[p.category],
              "builtin": True, "aliases": list(p.aliases)} for p in BUILTIN]
    for c in custom_rows or []:
        items.append({"name": c["name"], "category": c["category"], "category_label": CATEGORIES.get(c["category"], "Outra"),
                      "builtin": False, "aliases": c.get("aliases", []), "id": c.get("id")})
    return items
