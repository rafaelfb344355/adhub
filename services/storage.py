"""Armazenamento dos arquivos originais. Mesma interface para disco local (dev)
e Azure Blob Storage (produção, autenticado por Managed Identity)."""
from __future__ import annotations

import os
import uuid
from pathlib import Path

from werkzeug.utils import secure_filename


def _object_name(workspace_id: int, filename: str) -> str:
    safe = secure_filename(filename) or "arquivo"
    return f"ws-{workspace_id}/{uuid.uuid4().hex}_{safe[-120:]}"


class LocalStorage:
    def __init__(self, root: str):
        self.root = Path(root).resolve()

    def save(self, workspace_id: int, filename: str, data: bytes) -> str:
        name = _object_name(workspace_id, filename)
        path = (self.root / name).resolve()
        if self.root not in path.parents:
            raise ValueError("Caminho de armazenamento inválido.")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return name

    def delete(self, name: str) -> None:
        path = (self.root / name).resolve()
        if self.root in path.parents and path.exists():
            path.unlink()


class AzureBlobStorage:
    def __init__(self, account_url: str, container: str):
        from azure.identity import DefaultAzureCredential  # dependência só de produção
        from azure.storage.blob import BlobServiceClient
        self.client = BlobServiceClient(account_url, credential=DefaultAzureCredential())
        self.container = self.client.get_container_client(container)

    def save(self, workspace_id: int, filename: str, data: bytes) -> str:
        name = _object_name(workspace_id, filename)
        self.container.upload_blob(name, data, overwrite=False)
        return name

    def delete(self, name: str) -> None:
        self.container.delete_blob(name, delete_snapshots="include")


def build_storage(config) -> LocalStorage | AzureBlobStorage:
    account = config.get("AZURE_STORAGE_ACCOUNT_URL") or os.getenv("AZURE_STORAGE_ACCOUNT_URL")
    if account:
        return AzureBlobStorage(account, config.get("AZURE_STORAGE_CONTAINER", "imports"))
    return LocalStorage(config["UPLOAD_FOLDER"])
