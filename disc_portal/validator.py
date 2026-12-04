"""Sector-level disc validation, Redump DAT matching, and certificate generation."""

from __future__ import annotations

import hashlib
import html
import json
import re
import uuid
import xml.etree.ElementTree as ET
import zlib
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional


@dataclass
class ValidationReport:
    """Result of a full-disc sector validation pass."""

    report_id: str
    created_at: str
    drive_model: str
    drive_letter: str
    disc_title: str
    disc_type: str
    method: str  # "redumper" | "raw_sector_scan" | "image_verify"
    total_sectors: int
    sectors_verified: int
    bad_sectors: list[int] = field(default_factory=list)
    c2_errors: int = 0
    read_errors: int = 0
    total_bytes: int = 0
    crc32: str = ""
    md5: str = ""
    sha1: str = ""
    sha256: str = ""
    redump_match: Optional[str] = None
    passed: bool = False
    notes: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def compute_file_hashes(file_path: Path, chunk_size: int = 1024 * 1024) -> dict[str, str]:
    """Compute CRC32, MD5, SHA-1, and SHA-256 for a disc image file."""
    crc = 0
    md5 = hashlib.md5()
    sha1 = hashlib.sha1()
    sha256 = hashlib.sha256()

    with file_path.open("rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            crc = zlib.crc32(chunk, crc)
            md5.update(chunk)
            sha1.update(chunk)
            sha256.update(chunk)

    return {
        "crc32": f"{crc & 0xFFFFFFFF:08x}",
        "md5": md5.hexdigest(),
        "sha1": sha1.hexdigest(),
        "sha256": sha256.hexdigest(),
    }


def match_redump_dat(dats_dir: Path, sha1: str = "", md5: str = "", crc32: str = "") -> Optional[str]:
    """Search local Redump XML .dat files for a matching ROM hash."""
    if not dats_dir.exists() or not (sha1 or md5 or crc32):
        return None

    target_sha1 = sha1.lower()
    target_md5 = md5.lower()
    target_crc = crc32.lower()

    for dat_file in dats_dir.glob("*.dat"):
        try:
            tree = ET.parse(dat_file)
            root = tree.getroot()
            for game in root.findall(".//game"):
                game_name = game.attrib.get("name", "")
                for rom in game.findall("rom"):
                    r_sha1 = rom.attrib.get("sha1", "").lower()
                    r_md5 = rom.attrib.get("md5", "").lower()
                    r_crc = rom.attrib.get("crc", "").lower()
                    if (
                        (target_sha1 and r_sha1 == target_sha1)
                        or (target_md5 and r_md5 == target_md5)
                        or (target_crc and r_crc == target_crc)
                    ):
                        return f"{game_name} ({dat_file.stem})"
        except ET.ParseError:
            continue
    return None


def parse_redumper_log(log_text: str) -> tuple[int, int]:
    """Extract C2 error count and SCSI/read error count from Redumper output."""
    c2_errors = 0
    read_errors = 0

    for m in re.finditer(r"C2\s+errors?:\s*(\d+)", log_text, re.IGNORECASE):
        c2_errors += int(m.group(1))
    for m in re.finditer(r"(?:SCSI|read)\s+errors?:\s*(\d+)", log_text, re.IGNORECASE):
        read_errors += int(m.group(1))

    return c2_errors, read_errors


def scan_raw_device_sectors(
    device_path: str,
    total_bytes_hint: int = 0,
    sector_size: int = 2048,
    progress_cb: Optional[Callable[[int, int], None]] = None,
) -> dict:
    """
    Read every sector sequentially from a raw optical device (e.g. \\\\.\\D:) or image file
    to verify 100% physical readability and compute hashes.
    """
    block_sectors = 32  # 64 KB per read
    block_size = sector_size * block_sectors
    crc = 0
    md5 = hashlib.md5()
    sha1 = hashlib.sha1()
    sha256 = hashlib.sha256()

    total_read = 0
    sectors_verified = 0
    bad_sectors: list[int] = []
    expected_sectors = total_bytes_hint // sector_size if total_bytes_hint else 0

    with open(device_path, "rb", buffering=0) as f:
        current_sector = 0
        while True:
            try:
                data = f.read(block_size)
            except OSError:
                # Fall back to single-sector reads to pinpoint exact bad LBAs
                for offset in range(block_sectors):
                    lba = current_sector + offset
                    try:
                        f.seek(lba * sector_size)
                        sec_data = f.read(sector_size)
                        if not sec_data:
                            break
                        crc = zlib.crc32(sec_data, crc)
                        md5.update(sec_data)
                        sha1.update(sec_data)
                        sha256.update(sec_data)
                        total_read += len(sec_data)
                        sectors_verified += 1
                    except OSError:
                        bad_sectors.append(lba)
                current_sector += block_sectors
                if progress_cb and expected_sectors:
                    progress_cb(min(current_sector, expected_sectors), expected_sectors)
                continue

            if not data:
                break

            crc = zlib.crc32(data, crc)
            md5.update(data)
            sha1.update(data)
            sha256.update(data)
            read_secs = max(1, len(data) // sector_size)
            total_read += len(data)
            sectors_verified += read_secs
            current_sector += read_secs

            if progress_cb and expected_sectors:
                progress_cb(min(current_sector, expected_sectors), expected_sectors)

    total_sectors = max(sectors_verified + len(bad_sectors), expected_sectors)
    return {
        "total_sectors": total_sectors,
        "sectors_verified": sectors_verified,
        "bad_sectors": bad_sectors,
        "read_errors": len(bad_sectors),
        "total_bytes": total_read,
        "crc32": f"{crc & 0xFFFFFFFF:08x}",
        "md5": md5.hexdigest(),
        "sha1": sha1.hexdigest(),
        "sha256": sha256.hexdigest(),
    }


def render_certificate_html(report: ValidationReport) -> str:
    """Render a printable, buyer-ready HTML Sector Validation Certificate."""
    status_badge = (
        '<span class="badge pass">PASSED — 100% SECTORS VERIFIED</span>'
        if report.passed
        else '<span class="badge fail">FAILED — ERRORS DETECTED</span>'
    )
    redump_row = (
        f"<tr><th>Redump DAT Match</th><td>{html.escape(report.redump_match)}</td></tr>"
        if report.redump_match
        else ""
    )
    bad_list = ", ".join(str(s) for s in report.bad_sectors[:50]) if report.bad_sectors else "None (0 bad sectors)"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Disc Sector Validation Certificate — {html.escape(report.disc_title)}</title>
<style>
  body {{ font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; background: #0f172a; color: #e2e8f0; margin: 0; padding: 32px; }}
  .cert {{ max-width: 780px; margin: 0 auto; background: #1e293b; border: 2px solid #38bdf8; border-radius: 14px; padding: 32px; box-shadow: 0 20px 50px rgba(0,0,0,.45); }}
  h1 {{ margin: 0 0 6px; font-size: 24px; color: #f8fafc; }}
  .sub {{ color: #94a3b8; font-size: 13px; margin-bottom: 20px; }}
  .badge {{ display: inline-block; padding: 6px 14px; border-radius: 999px; font-weight: 700; font-size: 13px; letter-spacing: .04em; margin-bottom: 20px; }}
  .badge.pass {{ background: rgba(34,197,94,.18); color: #4ade80; border: 1px solid #22c55e; }}
  .badge.fail {{ background: rgba(239,68,68,.18); color: #f87171; border: 1px solid #ef4444; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 12px; }}
  th, td {{ text-align: left; padding: 10px 12px; border-bottom: 1px solid #334155; font-size: 14px; }}
  th {{ width: 220px; color: #94a3b8; font-weight: 600; }}
  td {{ font-family: ui-monospace, SFMono-Regular, Consolas, monospace; word-break: break-all; }}
  .footer {{ margin-top: 24px; font-size: 12px; color: #64748b; display: flex; justify-content: space-between; }}
  @media print {{ body {{ background: #fff; color: #000; }} .cert {{ border-color: #0284c7; background: #fff; box-shadow: none; }} th {{ color: #475569; }} td {{ border-color: #cbd5e1; }} }}
</style>
</head>
<body>
<div class="cert">
  <h1>Optical Disc Sector Validation Certificate</h1>
  <div class="sub">Report ID: {html.escape(report.report_id)} &bull; Generated: {html.escape(report.created_at)}</div>
  {status_badge}
  <table>
    <tr><th>Disc Title</th><td>{html.escape(report.disc_title)}</td></tr>
    <tr><th>Disc Type</th><td>{html.escape(report.disc_type)}</td></tr>
    <tr><th>Optical Drive</th><td>{html.escape(report.drive_model)} ({html.escape(report.drive_letter)})</td></tr>
    <tr><th>Validation Method</th><td>{html.escape(report.method)}</td></tr>
    <tr><th>Sectors Verified</th><td>{report.sectors_verified:,} / {report.total_sectors:,}</td></tr>
    <tr><th>Bad / Unreadable Sectors</th><td>{html.escape(bad_list)}</td></tr>
    <tr><th>C2 Errors</th><td>{report.c2_errors}</td></tr>
    <tr><th>Read Errors</th><td>{report.read_errors}</td></tr>
    <tr><th>Total Bytes Read</th><td>{report.total_bytes:,} bytes</td></tr>
    <tr><th>CRC32</th><td>{html.escape(report.crc32)}</td></tr>
    <tr><th>MD5</th><td>{html.escape(report.md5)}</td></tr>
    <tr><th>SHA-1</th><td>{html.escape(report.sha1)}</td></tr>
    <tr><th>SHA-256</th><td>{html.escape(report.sha256)}</td></tr>
    {redump_row}
    <tr><th>Notes</th><td>{html.escape(report.notes)}</td></tr>
  </table>
  <div class="footer">
    <span>Verified with Disc Preservation Portal</span>
    <span>Print or save as PDF to share with buyers</span>
  </div>
</div>
</body>
</html>
"""


def save_validation_report(report: ValidationReport, reports_dir: Path) -> tuple[Path, Path]:
    """Save JSON and HTML validation certificate files."""
    reports_dir.mkdir(parents=True, exist_ok=True)
    json_path = reports_dir / f"{report.report_id}.json"
    html_path = reports_dir / f"{report.report_id}.html"
    json_path.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
    html_path.write_text(render_certificate_html(report), encoding="utf-8")
    return json_path, html_path


def list_validation_reports(reports_dir: Path) -> list[dict]:
    """Return all saved validation reports sorted newest-first."""
    if not reports_dir.exists():
        return []
    items: list[dict] = []
    for p in reports_dir.glob("*.json"):
        try:
            items.append(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            continue
    items.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return items


def create_report_id(disc_title: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", disc_title).strip("-").lower()[:32] or "disc"
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{ts}-{slug}-{uuid.uuid4().hex[:6]}"
