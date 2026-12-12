"""Leitura de segredos: variável de ambiente (dev) ou Azure Key Vault (produção).

No Key Vault os nomes não aceitam "_" : SECRET_KEY é buscado como "SECRET-KEY".
Autenticação via Managed Identity (DefaultAzureCredential), sem chaves no código.
"""
import os
from functools import lru_cache


@lru_cache(maxsize=1)
def _vault_client():
    url = os.getenv("KEY_VAULT_URL")
    if not url:
        return None
    from azure.identity import DefaultAzureCredential  # import tardio: dependência opcional
    from azure.keyvault.secrets import SecretClient
    return SecretClient(vault_url=url, credential=DefaultAzureCredential())


def get_secret(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    if value:
        return value
    client = _vault_client()
    if client is not None:
        try:
            return client.get_secret(name.replace("_", "-")).value
        except Exception:  # segredo ausente/sem permissão: cai no default
            return default
    return default
