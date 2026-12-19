#!/usr/bin/env python3
"""Validate a static cloud-notes archive without modifying it."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

MAGIC = {
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".gif": (b"GIF87a", b"GIF89a"),
    ".heic": (b"\x00\x00\x00\x18ftypheic", b"\x00\x00\x00\x18ftypheix", b"\x00\x00\x00\x18ftypmif1"),
    ".pdf": (b"%PDF-",),
    ".mp4": (b"\x00\x00\x00\x18ftypmp42", b"\x00\x00\x00\x1cftypisom", b"\x00\x00\x00\x20ftypisom"),
    ".mov": (b"\x00\x00\x00\x14ftypqt  ",),
}


class ReferenceParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.references: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for name, value in attrs:
            if name in {"src", "href", "poster"} and value:
                self.references.append((tag, value))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def is_external(reference: str) -> bool:
    lowered = reference.strip().lower()
    return (
        not lowered
        or lowered.startswith(("#", "data:", "javascript:", "mailto:", "tel:", "http:", "https:", "//"))
    )


def validate(root: Path, check_magic: bool = True) -> dict[str, Any]:
    root = root.resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"archive directory does not exist: {root}")

    html_files = sorted(root.rglob("*.html"))
    references: list[dict[str, str]] = []
    missing: list[dict[str, str]] = []
    for html_file in html_files:
        parser = ReferenceParser()
        parser.feed(html_file.read_text(encoding="utf-8", errors="replace"))
        for tag, reference in parser.references:
            references.append({"page": str(html_file.relative_to(root)), "tag": tag, "reference": reference})
            if is_external(reference):
                continue
            parsed = urllib.parse.urlsplit(reference)
            relative = urllib.parse.unquote(parsed.path)
            target = (html_file.parent / relative).resolve()
            try:
                target.relative_to(root)
            except ValueError:
                missing.append({"page": str(html_file.relative_to(root)), "reference": reference, "reason": "path escapes archive"})
                continue
            if not target.exists():
                missing.append({"page": str(html_file.relative_to(root)), "reference": reference, "reason": "target not found"})

    media_files = sorted(
        path for path in root.rglob("*")
        if path.is_file() and path.suffix.lower() in set(MAGIC) | {".webp", ".m4v", ".mov", ".mp4"}
    )
    bad_magic: list[dict[str, str]] = []
    if check_magic:
        for media_file in media_files:
            signatures = MAGIC.get(media_file.suffix.lower())
            if not signatures:
                continue
            with media_file.open("rb") as handle:
                header = handle.read(32)
            if not any(header.startswith(signature) for signature in signatures):
                bad_magic.append({"file": str(media_file.relative_to(root)), "header": header[:16].hex()})

    manifest_path = root / "manifest.json"
    manifest_errors: list[str] = []
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(manifest, (dict, list)):
                manifest_errors.append("manifest root must be an object or array")
        except (OSError, ValueError) as exc:
            manifest_errors.append(str(exc))

    return {
        "root": str(root),
        "html_files": len(html_files),
        "local_references": sum(1 for item in references if not is_external(item["reference"])),
        "external_references": sum(1 for item in references if is_external(item["reference"])),
        "media_files": len(media_files),
        "media_bytes": sum(path.stat().st_size for path in media_files),
        "missing_references": missing,
        "bad_magic": bad_magic,
        "manifest_errors": manifest_errors,
        "ok": not missing and not bad_magic and not manifest_errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--skip-magic", action="store_true")
    parser.add_argument("--json", action="store_true", help="Print machine-readable report")
    parser.add_argument("--hash", action="store_true", help="Include SHA-256 for media files")
    args = parser.parse_args()
    try:
        report = validate(args.archive, not args.skip_magic)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.hash:
        report["sha256"] = {
            str(path.relative_to(args.archive.resolve())): sha256(path)
            for path in sorted(args.archive.resolve().rglob("*"))
            if path.is_file() and path.suffix.lower() in {".jpg", ".jpeg", ".png", ".gif", ".heic", ".mp4", ".mov", ".m4v", ".pdf"}
        }
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"HTML files: {report['html_files']}")
        print(f"Local references: {report['local_references']}")
        print(f"Media files: {report['media_files']} ({report['media_bytes']} bytes)")
        print(f"Missing references: {len(report['missing_references'])}")
        print(f"Bad media headers: {len(report['bad_magic'])}")
        print(f"Manifest errors: {len(report['manifest_errors'])}")
        print("Result:", "PASS" if report["ok"] else "FAIL")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
