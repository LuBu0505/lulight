#!/usr/bin/env python3
"""Export iCloud Notes through CloudKit Web Services using a saved login state.

The CloudKit base URL and query string must come from the current logged-in
browser session because they can contain account-specific parameters.
"""
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import datetime as dt
import gzip
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Iterable

UUID_RE = re.compile(rb"\$([0-9A-Fa-f-]{36})")
UTI_RE = re.compile(r"(?:public|com\.apple)[\w.\-]+")
EXT_BY_UTI = {
    "public.jpeg": ".jpg",
    "public.heic": ".heic",
    "public.png": ".png",
    "public.gif": ".gif",
    "com.apple.quicktime-movie": ".mov",
    "public.mpeg-4": ".mp4",
}


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def safe_name(value: str, limit: int = 80) -> str:
    value = re.sub(r"[\\/:*?\"<>|\r\n\t]+", "_", value or "")
    value = re.sub(r"\s+", " ", value).strip(" ._")
    return (value[:limit] or "untitled").replace("${f}", "_")


def b64decode_text(value: Any) -> str:
    try:
        return base64.b64decode(value or "").decode("utf-8", "replace")
    except (ValueError, TypeError):
        return ""


def read_varint(data: bytes, offset: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while offset < len(data):
        byte = data[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, offset
        shift += 7
        if shift > 70:
            raise ValueError("invalid protobuf varint")
    raise ValueError("truncated protobuf varint")


def protobuf_fields(data: bytes) -> list[tuple[int, int, Any]]:
    """Return (field_number, wire_type, value) tuples for a protobuf message."""
    result: list[tuple[int, int, Any]] = []
    offset = 0
    while offset < len(data):
        key, offset = read_varint(data, offset)
        number, wire_type = key >> 3, key & 7
        if number == 0:
            raise ValueError("invalid protobuf field number")
        if wire_type == 0:
            value, offset = read_varint(data, offset)
        elif wire_type == 1:
            if offset + 8 > len(data):
                raise ValueError("truncated fixed64")
            value = data[offset : offset + 8]
            offset += 8
        elif wire_type == 2:
            length, offset = read_varint(data, offset)
            if offset + length > len(data):
                raise ValueError("truncated length-delimited field")
            value = data[offset : offset + length]
            offset += length
        elif wire_type == 5:
            if offset + 4 > len(data):
                raise ValueError("truncated fixed32")
            value = data[offset : offset + 4]
            offset += 4
        else:
            raise ValueError(f"unsupported protobuf wire type: {wire_type}")
        result.append((number, wire_type, value))
    return result


def first_bytes(fields: Iterable[tuple[int, int, Any]], number: int) -> bytes | None:
    for field_number, wire_type, value in fields:
        if field_number == number and wire_type == 2 and isinstance(value, bytes):
            return value
    return None


def parse_note_document(encoded: str) -> tuple[str, list[dict[str, str]], str]:
    compressed = base64.b64decode(encoded)
    raw = gzip.decompress(compressed)
    root_fields = protobuf_fields(raw)
    document = first_bytes(root_fields, 2)
    if document is None:
        raise ValueError("document field 2 is missing")
    note = first_bytes(protobuf_fields(document), 3)
    if note is None:
        raise ValueError("note field 3 is missing")
    note_fields = protobuf_fields(note)
    text_bytes = first_bytes(note_fields, 2)
    if text_bytes is None:
        raise ValueError("note text field 2 is missing")
    text = text_bytes.decode("utf-8", "replace")
    slots: list[dict[str, str]] = []
    for number, wire_type, value in note_fields:
        if number != 5 or wire_type != 2 or not isinstance(value, bytes):
            continue
        uuid_match = UUID_RE.search(value)
        if not uuid_match:
            continue
        uti = ""
        try:
            for _, nested_wire, nested_value in protobuf_fields(value):
                if nested_wire != 2 or not isinstance(nested_value, bytes):
                    continue
                candidate = nested_value.decode("utf-8", "replace")
                if UTI_RE.fullmatch(candidate):
                    uti = candidate
                    break
        except ValueError:
            pass
        slots.append({"uuid": uuid_match.group(1).decode("ascii"), "uti": uti})
    return text, slots, text.count("\ufffc")


def format_timestamp(value: Any) -> str:
    try:
        return dt.datetime.fromtimestamp(float(value) / 1000).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OSError):
        return ""


class ICloudClient:
    def __init__(self, state_path: Path, base_url: str, query_string: str, retries: int = 4):
        state = json.loads(state_path.read_text(encoding="utf-8"))
        cookies = state.get("cookies", [])
        if not cookies:
            raise ValueError("storage state contains no cookies")
        self.cookie = "; ".join(f"{c['name']}={c['value']}" for c in cookies)
        self.base_url = base_url.rstrip("/") + "/"
        self.query_string = query_string.lstrip("?")
        self.retries = retries
        parsed = urllib.parse.urlparse(self.base_url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ValueError("CloudKit base URL must be an HTTPS URL")

    def url(self, path: str) -> str:
        return self.base_url + path + ("?" + self.query_string if self.query_string else "")

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(self.retries):
            try:
                request = urllib.request.Request(
                    self.url(path),
                    data=json.dumps(body).encode("utf-8"),
                    method="POST",
                    headers={
                        "Content-Type": "application/json",
                        "Cookie": self.cookie,
                        "Origin": "https://www.icloud.com.cn",
                        "Referer": "https://www.icloud.com.cn/",
                        "User-Agent": "Mozilla/5.0 Chrome/131.0 Safari/537.36",
                    },
                )
                with urllib.request.urlopen(request, timeout=60) as response:
                    data = json.loads(response.read())
                if "__error__" in data:
                    raise RuntimeError(str(data["__error__"]))
                return data
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:300]
                last_error = RuntimeError(f"HTTP {exc.code}: {detail}")
                if exc.code in (401, 403, 421):
                    break
            except Exception as exc:  # noqa: BLE001
                last_error = exc
            if attempt + 1 < self.retries:
                time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"CloudKit request failed: {last_error}")

    def sync_zone(self) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        token: str | None = None
        for page in range(1, 61):
            zone: dict[str, Any] = {"zoneID": {"zoneName": "Notes"}}
            if token:
                zone["syncToken"] = token
            response = self.post("changes/zone", {"zones": [zone], "resultsLimit": 200})
            zones = response.get("zones", [])
            if not zones:
                raise RuntimeError("changes/zone returned no zones")
            body = zones[0]
            batch = body.get("records", [])
            records.extend(batch)
            print(f"page {page}: +{len(batch)} records, total={len(records)}, more={body.get('moreComing')}", flush=True)
            next_token = body.get("syncToken")
            if not body.get("moreComing"):
                return records
            if not next_token or next_token == token:
                raise RuntimeError("pagination did not advance")
            token = next_token
        raise RuntimeError("zone sync exceeded 60 pages")

    def query_notes(self) -> list[dict[str, Any]]:
        response = self.post(
            "records/query",
            {
                "query": {
                    "recordType": "SearchIndexes",
                    "filterBy": [
                        {
                            "comparator": "EQUALS",
                            "fieldName": "indexName",
                            "fieldValue": {"value": "recents", "type": "STRING"},
                        }
                    ],
                    "sortBy": [{"fieldName": "modTime", "ascending": False}],
                },
                "zoneID": {"zoneName": "Notes"},
                "resultsLimit": 500,
            },
        )
        return response.get("records", [])

    def refresh_media_urls(self, record_names: list[str]) -> dict[str, str]:
        if not record_names:
            return {}
        response = self.post(
            "records/lookup",
            {
                "zoneID": {"zoneName": "Notes"},
                "records": [{"recordName": name} for name in record_names],
            },
        )
        urls: dict[str, str] = {}
        for record in response.get("records", []):
            asset = record.get("fields", {}).get("Asset", {}).get("value", {})
            if asset.get("downloadURL"):
                urls[record["recordName"]] = asset["downloadURL"]
        return urls


def normalize_notes(
    query_records: list[dict[str, Any]], zone_records: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    attachments = {r["recordName"]: r for r in zone_records if r.get("recordType") == "Attachment"}
    media = {r["recordName"]: r for r in zone_records if r.get("recordType") == "Media"}
    attachments_by_note: dict[str, list[dict[str, Any]]] = {}
    for attachment in attachments.values():
        note_id = attachment.get("fields", {}).get("Note", {}).get("value", {}).get("recordName")
        if note_id:
            attachments_by_note.setdefault(note_id, []).append(attachment)

    notes: list[dict[str, Any]] = []
    for record in query_records:
        fields = record.get("fields", {})
        title = b64decode_text(fields.get("TitleEncrypted", {}).get("value"))
        snippet = b64decode_text(fields.get("SnippetEncrypted", {}).get("value"))
        text = ""
        slots: list[dict[str, str]] = []
        placeholder_count = 0
        decode_error = ""
        try:
            text, slots, placeholder_count = parse_note_document(fields.get("TextDataEncrypted", {}).get("value", ""))
        except Exception as exc:  # noqa: BLE001 - locked/corrupt notes remain in manifest
            decode_error = str(exc)

        note_id = record["recordName"]
        ordered_attachments = sorted(
            attachments_by_note.get(note_id, []),
            key=lambda item: item.get("fields", {}).get("CreationDate", {}).get("value", 0),
        )
        files: list[dict[str, Any]] = []
        for attachment in ordered_attachments:
            media_id = attachment.get("fields", {}).get("Media", {}).get("value", {}).get("recordName")
            media_record = media.get(media_id or "")
            if not media_record:
                continue
            media_fields = media_record.get("fields", {})
            asset = media_fields.get("Asset", {}).get("value", {})
            files.append(
                {
                    "attachment": attachment["recordName"],
                    "media": media_record["recordName"],
                    "uti": attachment.get("fields", {}).get("UTI", {}).get("value", ""),
                    "size": asset.get("size", 0),
                    "download_url": asset.get("downloadURL", ""),
                    "filename": b64decode_text(media_fields.get("FilenameEncrypted", {}).get("value")),
                }
            )
        notes.append(
            {
                "id": note_id,
                "title": title,
                "snippet": snippet,
                "created": format_timestamp(fields.get("CreationDate", {}).get("value")),
                "modified": format_timestamp(fields.get("ModificationDate", {}).get("value")),
                "created_ms": fields.get("CreationDate", {}).get("value", 0),
                "modified_ms": fields.get("ModificationDate", {}).get("value", 0),
                "folder": fields.get("Folder", {}).get("value", {}).get("recordName", ""),
                "deleted": fields.get("Deleted", {}).get("value", 0),
                "text": text,
                "slots": slots,
                "placeholder_count": placeholder_count,
                "files": files,
                "decode_error": decode_error,
            }
        )
    notes.sort(key=lambda item: item["created_ms"])
    return notes, attachments, media


def media_destination(media_dir: Path, record_name: str, filename: str, uti: str) -> Path:
    extension = Path(filename).suffix.lower() or EXT_BY_UTI.get(uti, ".bin")
    if extension not in {".jpg", ".jpeg", ".png", ".gif", ".heic", ".mov", ".mp4", ".m4v", ".pdf"}:
        extension = ".bin"
    return media_dir / f"{safe_name(record_name)}__{safe_name(filename or ('file' + extension))}"


def fetch_url(url: str, cookie: str, offset: int | None = None, end: int | None = None) -> bytes:
    headers = {
        "Cookie": cookie,
        "User-Agent": "Mozilla/5.0 Chrome/131.0 Safari/537.36",
        "Referer": "https://www.icloud.com.cn/",
    }
    if offset is not None and end is not None:
        headers["Range"] = f"bytes={offset}-{end}"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=300) as response:
        return response.read()


def download_media(
    client: ICloudClient,
    media_records: dict[str, dict[str, Any]],
    attachments: dict[str, dict[str, Any]],
    media_dir: Path,
    workers: int,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    media_dir.mkdir(parents=True, exist_ok=True)
    uti_by_media: dict[str, str] = {}
    for attachment in attachments.values():
        media_id = attachment.get("fields", {}).get("Media", {}).get("value", {}).get("recordName")
        if media_id:
            uti_by_media[media_id] = attachment.get("fields", {}).get("UTI", {}).get("value", "")

    def destination_for(record_name: str) -> tuple[Path, int]:
        record = media_records[record_name]
        fields = record.get("fields", {})
        filename = b64decode_text(fields.get("FilenameEncrypted", {}).get("value"))
        destination = media_destination(media_dir, record_name, filename, uti_by_media.get(record_name, ""))
        return destination, int(fields.get("Asset", {}).get("value", {}).get("size", 0))

    def cached(record_name: str) -> bool:
        destination, size = destination_for(record_name)
        return destination.exists() and destination.stat().st_size == size

    def download_one(record_name: str, url: str) -> dict[str, Any]:
        destination, size = destination_for(record_name)
        if size <= 0:
            return {"media": record_name, "file": destination.name, "size": 0, "status": "empty"}
        temporary = destination.with_suffix(destination.suffix + ".part")
        try:
            if size <= 16 * 1024 * 1024:
                payload = fetch_url(url, client.cookie)
                if len(payload) != size:
                    raise ValueError(f"size mismatch: {len(payload)} != {size}")
                temporary.write_bytes(payload)
            else:
                segment_size = 4 * 1024 * 1024
                segments = [(start, min(start + segment_size, size) - 1) for start in range(0, size, segment_size)]
                failures: list[str] = []
                lock = threading.Lock()
                with temporary.open("wb") as handle:
                    handle.truncate(size)

                    def write_segment(bounds: tuple[int, int]) -> None:
                        start, end = bounds
                        last_error: Exception | None = None
                        for attempt in range(3):
                            try:
                                payload = fetch_url(url, client.cookie, start, end)
                                if len(payload) != end - start + 1:
                                    raise ValueError(f"short range: {len(payload)} != {end - start + 1}")
                                with lock:
                                    handle.seek(start)
                                    handle.write(payload)
                                return
                            except Exception as exc:  # noqa: BLE001
                                last_error = exc
                                if attempt < 2:
                                    time.sleep(1.5 * (attempt + 1))
                        with lock:
                            failures.append(str(last_error))

                    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, workers)) as executor:
                        list(executor.map(write_segment, segments))
                if failures:
                    raise RuntimeError(f"segment failures: {failures[:3]}")
            os.replace(temporary, destination)
            return {"media": record_name, "file": destination.name, "size": size, "status": "ok"}
        except Exception as exc:  # noqa: BLE001
            return {"media": record_name, "error": str(exc), "status": "failed"}

    results: dict[str, Any] = {}
    failures: list[dict[str, str]] = []
    for round_number in range(1, 5):
        missing = [name for name in media_records if not cached(name)]
        if not missing:
            break
        print(f"round {round_number}: missing={len(missing)}", flush=True)
        refreshed = client.refresh_media_urls(missing)
        round_failures: list[str] = []
        for name in missing:
            if name not in refreshed:
                round_failures.append(name)
                results[name] = {"media": name, "error": "lookup returned no downloadURL", "status": "failed"}
        downloadable = [name for name in missing if name in refreshed]
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
            futures = {executor.submit(download_one, name, refreshed[name]): name for name in downloadable}
            for completed, future in enumerate(concurrent.futures.as_completed(futures), 1):
                name = futures[future]
                result = future.result()
                results[name] = result
                if result["status"] == "failed":
                    round_failures.append(name)
                if completed % 25 == 0:
                    print(f"processed {completed}/{len(downloadable)}", flush=True)
        if not round_failures:
            break
        time.sleep(2 * round_number)

    for name in media_records:
        if name not in results:
            destination, size = destination_for(name)
            results[name] = {"media": name, "file": destination.name, "size": size, "status": "cached"}
        if results[name].get("status") == "failed":
            failures.append({"media": name, "error": results[name].get("error", "unknown error")})
    return results, failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--ck-base", required=True, help="Current CloudKit private base URL")
    parser.add_argument("--ck-query", default="", help="Current CloudKit query string")
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--workers", type=int, default=12)
    args = parser.parse_args()

    args.raw.mkdir(parents=True, exist_ok=True)
    client = ICloudClient(args.state, args.ck_base, args.ck_query)
    zone_records = client.sync_zone()
    query_records = client.query_notes()
    write_json(args.raw / "zone_records.json", zone_records)
    write_json(args.raw / "notes_query.json", query_records)
    notes, attachments, media = normalize_notes(query_records, zone_records)
    write_json(args.raw / "notes_full.json", notes)

    media_failures: list[dict[str, str]] = []
    if args.download:
        media_results, media_failures = download_media(
            client, media, attachments, args.raw / "media", max(1, args.workers)
        )
        write_json(args.raw / "media_index.json", media_results)
        write_json(args.raw / "download_fail.json", media_failures)

    summary = {
        "zone_records": len(zone_records),
        "notes": len(notes),
        "notes_with_text": sum(bool(note["text"]) for note in notes),
        "attachments": len(attachments),
        "media_records": len(media),
        "attachment_placeholders": sum(note["placeholder_count"] for note in notes),
        "decode_failures": [
            {"id": note["id"], "title": note["title"], "error": note["decode_error"]}
            for note in notes
            if note["decode_error"]
        ],
        "media_failures": media_failures,
    }
    write_json(args.raw / "export_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return 1 if summary["decode_failures"] or media_failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
