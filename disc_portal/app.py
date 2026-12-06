"""FastAPI web server for the Disc Preservation & Ripping Portal."""

from __future__ import annotations

import subprocess
from dataclasses import asdict
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import PortalConfig, load_config, save_config
from .disc_detector import detect_disc
from .inventory import (
    InventoryItem,
    add_or_update_item,
    delete_item,
    export_inventory_csv,
    inventory_summary,
    load_inventory,
    sync_inventory_from_nas,
)
from .rippers import JobManager, eject_drive, parse_makemkv_info_tracks
from .validator import list_validation_reports

STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI(title="Disc Preservation & Ripping Portal", version="1.0.0")
job_manager = JobManager()


class RipRequest(BaseModel):
    job_type: str  # "movie", "game", "music", "validate"
    title: str = "Auto"
    drive_letter: str
    year: Optional[int] = None
    platform: str = "Auto"
    artist: str = "Unknown Artist"
    album: str = ""
    drive_model: str = "ASUS BW-16D1HT"
    disc_type: str = "unknown"
    size_bytes: int = 0
    language_mode: Optional[str] = None
    season: int = 1
    start_episode: int = 1


class ConfigUpdate(BaseModel):
    drive_letter: Optional[str] = None
    nas_base_path: Optional[str] = None
    movies_subdir: Optional[str] = None
    tv_subdir: Optional[str] = None
    games_subdir: Optional[str] = None
    music_subdir: Optional[str] = None
    makemkv_path: Optional[str] = None
    redumper_path: Optional[str] = None
    ffmpeg_path: Optional[str] = None
    makemkv_min_length_sec: Optional[int] = None
    english_only: Optional[bool] = None
    auto_eject: Optional[bool] = None
    mp3_quality: Optional[str] = None
    validate_after_rip: Optional[bool] = None
    redumper_retries: Optional[int] = None


@app.get("/api/health")
def health() -> dict:
    cfg = load_config()
    return {
        "status": "ok",
        "tools": cfg.resolve_tools(),
        "nas_accessible": Path(cfg.nas_base_path).exists(),
    }


@app.get("/api/drives")
def get_drives() -> dict:
    drives = detect_disc()
    return {"drives": [d.to_dict() for d in drives]}


@app.get("/api/drives/tracks")
def scan_disc_tracks(drive: str = "/dev/sr0") -> dict:
    cfg = load_config()
    if not cfg.makemkv_path or not Path(cfg.makemkv_path).exists():
        raise HTTPException(status_code=400, detail="MakeMKV is not configured")
    proc = subprocess.run(
        [cfg.makemkv_path, "-r", f"--minlength={cfg.makemkv_min_length_sec}", "info", f"dev:{drive}"],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=60,
    )
    tracks = parse_makemkv_info_tracks(proc.stdout)
    return {"drive": drive, "titles": tracks}


@app.post("/api/drives/eject")
def eject_optical_drive(drive: str = "/dev/sr0") -> dict:
    ok = eject_drive(drive)
    return {"drive": drive, "ejected": ok}


@app.get("/api/config")
def get_config() -> dict:
    cfg = load_config()
    tools = cfg.resolve_tools()
    return {"config": asdict(cfg), "tools": tools}


@app.put("/api/config")
def update_config(payload: ConfigUpdate) -> dict:
    cfg = load_config()
    for field_name, val in payload.model_dump(exclude_none=True).items():
        setattr(cfg, field_name, val)
    save_config(cfg)
    return {"config": asdict(cfg), "tools": cfg.resolve_tools()}


@app.post("/api/jobs")
def create_job(req: RipRequest) -> dict:
    if req.job_type not in {"movie", "tv", "game", "music", "validate"}:
        raise HTTPException(status_code=400, detail="Invalid job_type")
    title = req.title.strip() or "Auto"
    cfg = load_config()
    job = job_manager.start_rip_job(
        cfg=cfg,
        job_type=req.job_type,
        title=title,
        drive_letter=req.drive_letter.strip(),
        year=req.year,
        platform=req.platform,
        artist=req.artist,
        album=req.album,
        drive_model=req.drive_model,
        disc_type=req.disc_type,
        size_bytes=req.size_bytes,
        language_mode=req.language_mode,
        season=req.season,
        start_episode=req.start_episode,
    )
    return {"job": job.to_dict()}


@app.get("/api/jobs")
def get_jobs() -> dict:
    return {"jobs": job_manager.list_jobs()}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    job = job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"job": job}


@app.get("/api/reports")
def get_reports() -> dict:
    cfg = load_config()
    return {"reports": list_validation_reports(Path(cfg.reports_dir))}


@app.get("/api/reports/{report_id}/html", response_class=HTMLResponse)
def get_report_html(report_id: str) -> HTMLResponse:
    cfg = load_config()
    html_path = Path(cfg.reports_dir) / f"{report_id}.html"
    if not html_path.is_file():
        raise HTTPException(status_code=404, detail="Report certificate not found")
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))


@app.get("/api/reports/{report_id}/json")
def get_report_json(report_id: str) -> FileResponse:
    cfg = load_config()
    json_path = Path(cfg.reports_dir) / f"{report_id}.json"
    if not json_path.is_file():
        raise HTTPException(status_code=404, detail="Report JSON not found")
    return FileResponse(json_path, media_type="application/json", filename=f"{report_id}.json")


@app.get("/api/inventory")
def get_inventory() -> dict:
    return inventory_summary(load_inventory())


@app.post("/api/inventory/scan")
def scan_nas_inventory() -> dict:
    cfg = load_config()
    items = sync_inventory_from_nas(cfg)
    return inventory_summary(items)


@app.delete("/api/inventory/{item_id}")
def remove_inventory_item(item_id: str) -> dict:
    if not delete_item(item_id):
        raise HTTPException(status_code=404, detail="Inventory item not found")
    return {"deleted": item_id}


@app.get("/api/inventory/export.csv")
def export_inventory() -> PlainTextResponse:
    csv_text = export_inventory_csv(load_inventory())
    return PlainTextResponse(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=disc_inventory.csv"},
    )


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse((STATIC_DIR / "index.html").read_text(encoding="utf-8"))
