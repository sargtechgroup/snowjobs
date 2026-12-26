import mimetypes
import os
from pathlib import Path

import requests

# `or`, not a default= argument: the platform sets this to "" when it has no value.
STORAGE_BASE = (os.environ.get("INTEGRATION_PROXY_URL") or "").strip() or "https://integrations.emergentagent.com"
STORAGE_URL = STORAGE_BASE.rstrip("/") + "/objstore/api/v1/storage"
APP_NAME = "groundworkr"


def _local_root() -> Path:
    custom = (os.environ.get("UPLOAD_DIR") or "").strip()
    if custom:
        root = Path(custom)
    elif os.environ.get("WEBSITE_SITE_NAME") and Path("/home/site").exists():
        # Azure App Service Linux persistent storage (survives restarts & deployments)
        root = Path("/home/site/uploads")
    else:
        root = Path(__file__).parent / "uploads"
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def _safe_target(path: str) -> Path:
    root = _local_root()
    clean = path.lstrip("/\\").replace("\\", "/")
    target = (root / clean).resolve()
    if root != target and root not in target.parents:
        raise ValueError("Invalid storage path")
    return target


def put_object(path: str, data: bytes, content_type: str) -> dict:
    key = (os.environ.get("EMERGENT_STORAGE_KEY") or "").strip()
    if key:
        resp = requests.put(
            f"{STORAGE_URL}/objects/{path}",
            headers={"X-Storage-Key": key, "Content-Type": content_type},
            data=data,
            timeout=120,
        )
        resp.raise_for_status()
        return resp.json()

    target = _safe_target(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return {"path": path, "size": len(data)}


def get_object(path: str) -> tuple[bytes, str]:
    key = (os.environ.get("EMERGENT_STORAGE_KEY") or "").strip()
    if key:
        resp = requests.get(
            f"{STORAGE_URL}/objects/{path}",
            headers={"X-Storage-Key": key},
            timeout=60,
        )
        resp.raise_for_status()
        return resp.content, resp.headers.get("Content-Type", "application/octet-stream")

    target = _safe_target(path)
    if not target.is_file():
        raise FileNotFoundError(path)
    ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return target.read_bytes(), ctype
