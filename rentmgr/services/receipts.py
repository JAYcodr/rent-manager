"""收据偏好：收款人、印章、收款码。文件放在当前数据库旁边，随数据目录走。"""

from __future__ import annotations

import json
import os
import shutil

from rentmgr.db.connection_paths import APP_DIR, _resolve_db_path

_PREFS_NAME = "receipt_prefs.json"
_IMAGE_LIMIT = 2 * 1024 * 1024
_STAMP_NAMES = ("stamp.png", "stamp.jpg", "stamp.jpeg", "stamp.gif")
_QR_NAMES = ("pay_qr.png", "pay_qr.jpg", "pay_qr.jpeg", "pay_qr.gif")
_SIGNATURE_NAMES = ("signature.png", "signature.jpg", "signature.jpeg", "signature.gif")


def receipt_home() -> str:
    home = os.path.dirname(_resolve_db_path())
    os.makedirs(home, exist_ok=True)
    return home


def _prefs_path() -> str:
    return os.path.join(receipt_home(), _PREFS_NAME)


def load_receipt_prefs() -> dict:
    path = _prefs_path()
    if not os.path.isfile(path):
        return {"payee_name": ""}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError, TypeError):
        return {"payee_name": ""}
    if not isinstance(data, dict):
        return {"payee_name": ""}
    return {"payee_name": str(data.get("payee_name") or "").strip()}


def save_payee_name(name: str) -> str:
    payee = str(name or "").strip()
    path = _prefs_path()
    payload = {"payee_name": payee}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    os.replace(tmp, path)
    return payee


def _first_existing(names: tuple[str, ...]) -> str:
    home = receipt_home()
    for name in names:
        path = os.path.join(home, name)
        if os.path.isfile(path):
            return path
    return ""


def stamp_image_path() -> str:
    found = _first_existing(_STAMP_NAMES)
    if found:
        return found
    legacy = os.path.join(APP_DIR, "stamp.png")
    if os.path.isfile(legacy):
        return legacy
    return ""


def qr_image_path() -> str:
    return _first_existing(_QR_NAMES)


def signature_image_path() -> str:
    return _first_existing(_SIGNATURE_NAMES)


def _image_suffix(source: str) -> str:
    with open(source, "rb") as handle:
        head = handle.read(16)
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if head.startswith(b"\xff\xd8"):
        return ".jpg"
    if head.startswith(b"GIF87a") or head.startswith(b"GIF89a"):
        return ".gif"
    raise ValueError("请选择 PNG、JPG 或 GIF 图片")


def install_receipt_image(kind: str, source: str) -> str:
    if kind not in ("stamp", "qr", "signature"):
        raise ValueError("只能保存印章、电子签名或收款码")
    source = os.path.abspath(source)
    if not os.path.isfile(source):
        raise ValueError("找不到所选图片")
    size = os.path.getsize(source)
    if size <= 0 or size > _IMAGE_LIMIT:
        raise ValueError("图片不能为空，且不能超过 2MB")
    suffix = _image_suffix(source)
    if kind == "stamp":
        prefix, names = "stamp", _STAMP_NAMES
    elif kind == "signature":
        prefix, names = "signature", _SIGNATURE_NAMES
    else:
        prefix, names = "pay_qr", _QR_NAMES
    home = receipt_home()
    for name in names:
        old = os.path.join(home, name)
        if os.path.isfile(old):
            os.remove(old)
    dest = os.path.join(home, prefix + suffix)
    shutil.copyfile(source, dest)
    return dest


def save_signature_png_bytes(raw: bytes) -> str:
    """将前端手写板导出的 PNG 字节保存为电子签名图片。"""
    if not raw or len(raw) > _IMAGE_LIMIT:
        raise ValueError("签名图片不能为空，且不能超过 2MB")
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("电子签名仅支持 PNG 图片格式")
    home = receipt_home()
    for name in _SIGNATURE_NAMES:
        old = os.path.join(home, name)
        if os.path.isfile(old):
            os.remove(old)
    dest = os.path.join(home, "signature.png")
    tmp = dest + ".tmp"
    with open(tmp, "wb") as handle:
        handle.write(raw)
    os.replace(tmp, dest)
    return dest


def clear_signature_image() -> None:
    home = receipt_home()
    for name in _SIGNATURE_NAMES:
        old = os.path.join(home, name)
        if os.path.isfile(old):
            os.remove(old)


def save_qr_copy(dest: str) -> str:
    source = qr_image_path()
    if not source:
        raise ValueError("还没有设置收款码图片")
    dest = os.path.abspath(dest)
    parent = os.path.dirname(dest)
    if parent:
        os.makedirs(parent, exist_ok=True)
    shutil.copyfile(source, dest)
    return dest
