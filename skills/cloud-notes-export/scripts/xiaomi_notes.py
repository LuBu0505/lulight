#!/usr/bin/env python3
"""Export Xiaomi Cloud notes and media using a Playwright storage state.

Only standard-library dependencies are required. The script reads cloud data and
writes a local raw cache; it never modifies or deletes cloud notes.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import html
import json
import mimetypes
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

BASE = "https://i.mi.com"
REFERER = BASE + "/note/h5"
TOKEN_RE = re.compile(r"(?<![\w.])(\d{6,}\.[A-Za-z0-9_-]{10,})")
IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.IGNORECASE | re.DOTALL)
URL_RE = re.compile(r"https?://[^\s<>\"']+")


def load_cookie(state_path: Path) -> str:
    state = json.loads(state_path.read_text(encoding="utf-8"))
    cookies = state.get("cookies", [])
    if not cookies:
        raise ValueError("storage state contains no cookies")
    return "; ".join(f"{c['name']}={c['value']}" for c in cookies)


def safe_name(value: str, limit: int = 80) -> str:
    value = re.sub(r"[\\/:*?\"<>|\r\n\t]+", "_", value or "")
    value = re.sub(r"\s+", " ", value).strip(" ._")
    return (value[:limit] or "untitled").replace("${f}", "_")


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(temporary, path)


class XiaomiClient:
    def __init__(self, state_path: Path, retries: int = 4):
        self.cookie = load_cookie(state_path)
        self.retries = retries

    def request_json(self, url: str) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(self.retries):
            try:
                request = urllib.request.Request(
                    url,
                    headers={
                        "Cookie": self.cookie,
                        "Referer": REFERER,
                        "User-Agent": "Mozilla/5.0 Chrome/131.0 Safari/537.36",
                        "Accept": "application/json, text/plain, */*",
                    },
                )
                with urllib.request.urlopen(request, timeout=45) as response:
                    payload = response.read()
                data = json.loads(payload.decode("utf-8", "replace"))
                if data.get("result") != "ok" or data.get("code") != 0:
                    raise RuntimeError(f"API error: {payload[:300]!r}")
                return data
            except Exception as exc:  # noqa: BLE001 - retry transport/API failures
                last_error = exc
                if attempt + 1 < self.retries:
                    time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"request failed after {self.retries} attempts: {last_error}")

    def list_all(self) -> tuple[list[dict[str, Any]], dict[str, str]]:
        notes: list[dict[str, Any]] = []
        folders: dict[str, str] = {}
        seen: set[str] = set()
        sync_tag: str | None = None
        for page in range(1, 201):
            params: dict[str, Any] = {"limit": 200, "ts": int(time.time() * 1000)}
            if sync_tag:
                params["syncTag"] = sync_tag
            data = self.request_json(BASE + "/note/full/page?" + urllib.parse.urlencode(params))
            body = data.get("data", {})
            for folder in body.get("folders", []):
                if folder.get("type") == "folder" and folder.get("id"):
                    folders[str(folder["id"])] = str(folder.get("subject", ""))
            added = 0
            for entry in body.get("entries", []):
                entry_id = str(entry.get("id", ""))
                if entry.get("type") == "note" and entry_id and entry_id not in seen:
                    seen.add(entry_id)
                    notes.append(entry)
                    added += 1
            print(
                f"page {page}: +{added} notes, total={len(notes)}, "
                f"lastPage={body.get('lastPage')}",
                flush=True,
            )
            next_tag = body.get("syncTag")
            if body.get("lastPage") or not next_tag or next_tag == sync_tag:
                break
            sync_tag = str(next_tag)
            time.sleep(0.15)
        else:
            raise RuntimeError("pagination exceeded 200 pages")
        return notes, folders

    def fetch_details(self, raw_dir: Path, notes: list[dict[str, Any]]) -> dict[str, Any]:
        details_dir = raw_dir / "notes"
        details_dir.mkdir(parents=True, exist_ok=True)
        failures: dict[str, str] = {}
        for index, entry in enumerate(notes, 1):
            note_id = str(entry["id"])
            destination = details_dir / f"{safe_name(note_id)}.json"
            if destination.exists():
                continue
            try:
                url = f"{BASE}/note/note/{urllib.parse.quote(note_id)}/?ts={int(time.time() * 1000)}"
                write_json(destination, self.request_json(url))
            except Exception as exc:  # noqa: BLE001
                failures[note_id] = str(exc)
                print(f"FAIL detail {note_id}: {exc}", file=sys.stderr, flush=True)
            if index % 25 == 0:
                print(f"details {index}/{len(notes)}", flush=True)
            time.sleep(0.06)
        return failures


def extract_tokens(content: str) -> list[str]:
    tokens: list[str] = []
    for match in TOKEN_RE.finditer(content):
        token = match.group(1)
        if token not in tokens:
            tokens.append(token)
    return tokens


def parse_extra(raw: str | None) -> dict[str, Any]:
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


def plain_text(content: str) -> str:
    value = IMG_TAG_RE.sub("", content)
    value = TOKEN_RE.sub("", value)
    value = re.sub(r"<[^>]+>", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def build_note_index(raw_dir: Path) -> tuple[list[dict[str, Any]], dict[str, list[str]]]:
    index = json.loads((raw_dir / "index.json").read_text(encoding="utf-8"))
    normalized: list[dict[str, Any]] = []
    note_tokens: dict[str, list[str]] = {}
    for entry in index.get("notes", []):
        note_id = str(entry["id"])
        detail_path = raw_dir / "notes" / f"{safe_name(note_id)}.json"
        if not detail_path.exists():
            continue
        detail = json.loads(detail_path.read_text(encoding="utf-8")).get("data", {}).get("entry", {})
        content = detail.get("content") or ""
        extra = parse_extra(detail.get("extraInfo"))
        text = plain_text(content)
        tokens = extract_tokens(content)
        note_tokens[note_id] = tokens
        normalized.append(
            {
                "id": note_id,
                "title": (extra.get("title") or detail.get("subject") or text[:60] or "未命名笔记").strip(),
                "subject": detail.get("subject", ""),
                "folder_id": detail.get("folderId", entry.get("folderId", "")),
                "created": detail.get("createTime", entry.get("createTime")),
                "modified": detail.get("modifyTime", entry.get("modifyTime")),
                "content": content,
                "text": text,
                "media_tokens": tokens,
            }
        )
    return normalized, note_tokens


def download_media(
    client: XiaomiClient,
    raw_dir: Path,
    note_tokens: dict[str, list[str]],
    workers: int,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    files_dir = raw_dir / "files"
    files_dir.mkdir(parents=True, exist_ok=True)
    all_tokens = sorted({token for tokens in note_tokens.values() for token in tokens})
    print(f"unique media files: {len(all_tokens)}", flush=True)

    def download(token: str) -> tuple[str, dict[str, Any]]:
        stem = token.replace(".", "_")
        for cached in files_dir.glob(stem + ".*"):
            if cached.name.endswith(".meta.json"):
                continue
            try:
                metadata = json.loads(Path(str(cached) + ".meta.json").read_text(encoding="utf-8"))
                if cached.stat().st_size == metadata.get("size"):
                    return token, metadata
            except (OSError, ValueError):
                pass
        url = BASE + "/file/full?" + urllib.parse.urlencode({"type": "note_img", "fileid": token})
        last_error: Exception | None = None
        for attempt in range(4):
            try:
                request = urllib.request.Request(
                    url,
                    headers={
                        "Cookie": client.cookie,
                        "Referer": REFERER,
                        "User-Agent": "Mozilla/5.0 Chrome/131.0 Safari/537.36",
                    },
                )
                with urllib.request.urlopen(request, timeout=90) as response:
                    payload = response.read()
                    content_type = (response.headers.get("Content-Type") or "").split(";")[0].lower()
                if "json" in content_type or payload.lstrip().startswith((b"{", b"[")):
                    raise RuntimeError(f"unexpected JSON response: {payload[:160]!r}")
                if not payload:
                    raise RuntimeError("empty media response")
                extension = {
                    "image/jpeg": ".jpg",
                    "image/png": ".png",
                    "image/gif": ".gif",
                    "image/webp": ".webp",
                    "image/bmp": ".bmp",
                    "video/mp4": ".mp4",
                    "video/quicktime": ".mov",
                }.get(content_type) or mimetypes.guess_extension(content_type) or ".bin"
                destination = files_dir / f"{stem}{extension}"
                temporary = destination.with_suffix(destination.suffix + ".part")
                temporary.write_bytes(payload)
                os.replace(temporary, destination)
                metadata = {
                    "fileid": token,
                    "file": destination.name,
                    "mime": content_type,
                    "size": len(payload),
                }
                write_json(Path(str(destination) + ".meta.json"), metadata)
                return token, metadata
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if attempt < 3:
                    time.sleep(1.5 * (attempt + 1))
        return token, {"fileid": token, "error": str(last_error)}

    results: dict[str, Any] = {}
    failures: list[dict[str, str]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        for completed, (token, metadata) in enumerate(executor.map(download, all_tokens), 1):
            results[token] = metadata
            if "error" in metadata:
                failures.append({"fileid": token, "error": metadata["error"]})
            if completed % 50 == 0:
                print(f"downloaded {completed}/{len(all_tokens)}", flush=True)
    return results, failures


def content_to_html(content: str, local_images: dict[str, str]) -> str:
    def image_placeholder(match: re.Match[str]) -> str:
        token_match = TOKEN_RE.search(match.group(0))
        token = token_match.group(1) if token_match else ""
        filename = local_images.get(token)
        return f"{{{{IMG:{filename}}}}}" if filename else ""

    value = IMG_TAG_RE.sub(image_placeholder, content)
    value = TOKEN_RE.sub(lambda m: f"{{{{IMG:{local_images[m.group(1)]}}}}}" if m.group(1) in local_images else "", value)
    value = html.escape(value)
    replacements = {
        "&lt;center&gt;": '<div class="center">',
        "&lt;/center&gt;": "</div>",
        "&lt;size&gt;": '<span class="size">',
        "&lt;/size&gt;": "</span>",
        "&lt;b&gt;": "<strong>",
        "&lt;/b&gt;": "</strong>",
        "&lt;text&gt;": '<p class="indent">',
        "&lt;/text&gt;": "</p>",
    }
    for old, new in replacements.items():
        value = value.replace(old, new)
    value = URL_RE.sub(
        lambda m: f'<a href="{html.escape(m.group(0), quote=True)}" target="_blank" rel="noopener noreferrer">{html.escape(m.group(0))}</a>',
        value,
    )
    value = value.replace("\n", "<br>").replace("☺", "")
    return re.sub(r"\{\{IMG:([^}]+)\}\}", r'<figure><img src="\1" alt="笔记图片" loading="lazy"></figure>', value)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True, help="Playwright storage state JSON")
    parser.add_argument("--raw", type=Path, required=True, help="Raw cache directory")
    parser.add_argument("--download", action="store_true", help="Download referenced media")
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()

    args.raw.mkdir(parents=True, exist_ok=True)
    client = XiaomiClient(args.state)
    notes, folders = client.list_all()
    write_json(args.raw / "index.json", {"notes": notes, "folders": folders})
    detail_failures = client.fetch_details(args.raw, notes)
    normalized, note_tokens = build_note_index(args.raw)
    write_json(args.raw / "notes.json", normalized)
    write_json(args.raw / "note_files.json", note_tokens)

    media_failures: list[dict[str, str]] = []
    if args.download:
        media_results, media_failures = download_media(client, args.raw, note_tokens, max(1, args.workers))
        write_json(args.raw / "media_index.json", media_results)
        local_images = {
            token: str(Path(meta["file"]).relative_to(args.raw / "files"))
            for token, meta in media_results.items()
            if "file" in meta
        }
        for note in normalized:
            note["html"] = content_to_html(note["content"], local_images)
        write_json(args.raw / "notes_with_html.json", normalized)

    summary = {
        "notes_listed": len(notes),
        "notes_exported": len(normalized),
        "folders": len(folders),
        "detail_failures": detail_failures,
        "media_failures": media_failures,
    }
    write_json(args.raw / "export_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return 1 if detail_failures or media_failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
