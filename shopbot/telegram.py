from __future__ import annotations

import json
import mimetypes
import tempfile
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any


class TelegramError(RuntimeError):
    pass


PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}


class TelegramAPI:
    def __init__(self, token: str):
        self.base_url = f"https://api.telegram.org/bot{token}/"
        self.file_url = f"https://api.telegram.org/file/bot{token}/"

    def method(self, name: str, payload: dict[str, Any] | None = None, timeout: int = 65) -> Any:
        data = json.dumps(payload or {}).encode("utf-8")
        request = urllib.request.Request(
            self.base_url + name,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise TelegramError(f"{name}: HTTP {exc.code}: {body}") from exc
        except urllib.error.URLError as exc:
            raise TelegramError(f"{name}: {exc}") from exc
        if not result.get("ok"):
            raise TelegramError(f"{name}: {result}")
        return result.get("result")

    def get_updates(self, offset: int | None) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {"timeout": 30, "allowed_updates": ["message", "callback_query"]}
        if offset is not None:
            payload["offset"] = offset
        return self.method("getUpdates", payload, timeout=40)

    def send_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
        parse_mode: str = "HTML",
        disable_web_page_preview: bool = True,
    ) -> Any:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": parse_mode,
            "disable_web_page_preview": disable_web_page_preview,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        return self.method("sendMessage", payload)

    def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> Any:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "parse_mode": "HTML",
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        return self.method("editMessageText", payload)

    def answer_callback(self, callback_query_id: str, text: str | None = None, alert: bool = False) -> Any:
        payload: dict[str, Any] = {"callback_query_id": callback_query_id, "show_alert": alert}
        if text:
            payload["text"] = text
        return self.method("answerCallbackQuery", payload)

    def get_file(self, file_id: str) -> dict[str, Any]:
        return self.method("getFile", {"file_id": file_id})

    def download_file(self, file_path: str) -> bytes:
        with urllib.request.urlopen(self.file_url + file_path, timeout=60) as response:
            return response.read()

    def send_document_or_photo(
        self,
        chat_id: int,
        path: Path,
        caption: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> Any:
        suffix = path.suffix.lower()
        if suffix in PHOTO_EXTENSIONS:
            try:
                return self._send_file("sendPhoto", chat_id, "photo", path, caption, reply_markup)
            except TelegramError:
                converted = self._convert_to_jpeg(path)
                if converted:
                    try:
                        return self._send_file("sendPhoto", chat_id, "photo", converted, caption, reply_markup)
                    finally:
                        converted.unlink(missing_ok=True)
                return self._send_file("sendDocument", chat_id, "document", path, caption, reply_markup)
        converted = self._convert_to_jpeg(path)
        if converted:
            try:
                return self._send_file("sendPhoto", chat_id, "photo", converted, caption, reply_markup)
            finally:
                converted.unlink(missing_ok=True)
        return self._send_file("sendDocument", chat_id, "document", path, caption, reply_markup)

    @staticmethod
    def _convert_to_jpeg(path: Path) -> Path | None:
        try:
            from PIL import Image, ImageOps
        except ImportError:
            return None

        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".jpg")
        tmp_path = Path(tmp.name)
        tmp.close()
        try:
            with Image.open(path) as image:
                if getattr(image, "is_animated", False):
                    image.seek(0)
                image = ImageOps.exif_transpose(image)
                if image.mode in {"RGBA", "LA"} or (image.mode == "P" and "transparency" in image.info):
                    rgba = image.convert("RGBA")
                    background = Image.new("RGB", rgba.size, (255, 255, 255))
                    background.paste(rgba, mask=rgba.getchannel("A"))
                    image = background
                else:
                    image = image.convert("RGB")
                image.thumbnail((4096, 4096))
                image.save(tmp_path, "JPEG", quality=90, optimize=True)
            return tmp_path
        except Exception:
            tmp_path.unlink(missing_ok=True)
            return None

    def _send_file(
        self,
        method: str,
        chat_id: int,
        file_field: str,
        path: Path,
        caption: str,
        reply_markup: dict[str, Any] | None,
    ) -> Any:
        fields: dict[str, str] = {
            "chat_id": str(chat_id),
            "caption": caption,
            "parse_mode": "HTML",
        }
        if reply_markup is not None:
            fields["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
        data, content_type = self._multipart(fields, file_field, path)
        request = urllib.request.Request(
            self.base_url + method,
            data=data,
            headers={"Content-Type": content_type},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                result = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise TelegramError(f"{method}: HTTP {exc.code}: {body}") from exc
        if not result.get("ok"):
            raise TelegramError(f"{method}: {result}")
        return result.get("result")

    @staticmethod
    def _multipart(fields: dict[str, str], file_field: str, path: Path) -> tuple[bytes, str]:
        boundary = "----codexform" + uuid.uuid4().hex
        chunks: list[bytes] = []
        for key, value in fields.items():
            chunks.extend(
                [
                    f"--{boundary}\r\n".encode(),
                    f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode(),
                    value.encode("utf-8"),
                    b"\r\n",
                ]
            )
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        chunks.extend(
            [
                f"--{boundary}\r\n".encode(),
                f'Content-Disposition: form-data; name="{file_field}"; filename="{path.name}"\r\n'.encode(),
                f"Content-Type: {mime}\r\n\r\n".encode(),
                path.read_bytes(),
                b"\r\n",
                f"--{boundary}--\r\n".encode(),
            ]
        )
        return b"".join(chunks), f"multipart/form-data; boundary={boundary}"
