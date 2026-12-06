"""Configuration management and tool auto-discovery for Disc Portal."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = BASE_DIR / "config.json"
DEFAULT_STAGING_DIR = BASE_DIR / "staging"
DEFAULT_REPORTS_DIR = BASE_DIR / "reports"
DEFAULT_DATS_DIR = BASE_DIR / "dats"


def _find_executable(names: list[str], extra_paths: list[Path]) -> str:
    """Locate an executable on PATH or in known Windows installation directories."""
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    for candidate in extra_paths:
        if candidate.is_file():
            return str(candidate)
    return ""


def discover_tools() -> dict[str, str]:
    """Auto-detect MakeMKV, Redumper, and FFmpeg on Windows or Linux."""
    tools_dir = BASE_DIR / "tools"
    program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    program_files_x86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))

    makemkv = _find_executable(
        ["makemkvcon64.exe", "makemkvcon.exe", "makemkvcon64", "makemkvcon"],
        [
            program_files_x86 / "MakeMKV" / "makemkvcon64.exe",
            program_files / "MakeMKV" / "makemkvcon64.exe",
            program_files_x86 / "MakeMKV" / "makemkvcon.exe",
            tools_dir / "makemkvcon64.exe",
            tools_dir / "makemkvcon",
            Path("/usr/bin/makemkvcon"),
            Path("/usr/local/bin/makemkvcon"),
        ],
    )
    redumper = _find_executable(
        ["redumper.exe", "redumper"],
        [
            tools_dir / "redumper.exe",
            tools_dir / "redumper",
            tools_dir / "redumper" / "redumper.exe",
            program_files / "redumper" / "redumper.exe",
            program_files_x86 / "Redumper" / "Programs" / "Redumper" / "bin" / "redumper.exe",
            Path(r"G:\BackUp\Tools\Redumper\Programs\Redumper\bin\redumper.exe"),
            Path(r"C:\Tools\MPF\Programs\Redumper\bin\redumper.exe"),
            Path(r"C:\MPF\Programs\Redumper\bin\redumper.exe"),
            Path("/usr/local/bin/redumper"),
            Path("/usr/bin/redumper"),
        ],
    )
    ffmpeg = _find_executable(
        ["ffmpeg.exe", "ffmpeg"],
        [
            tools_dir / "ffmpeg.exe",
            tools_dir / "ffmpeg",
            program_files / "ffmpeg" / "bin" / "ffmpeg.exe",
            Path("/usr/bin/ffmpeg"),
            Path("/usr/local/bin/ffmpeg"),
        ],
    )
    return {
        "makemkv_path": makemkv,
        "redumper_path": redumper,
        "ffmpeg_path": ffmpeg,
    }


def _default_drive() -> str:
    return "D:" if os.name == "nt" else "/dev/sr0"


def _default_nas_path() -> str:
    return r"Z:\Media" if os.name == "nt" else "/srv/drobo/Media"


@dataclass
class PortalConfig:
    """Persistent configuration for the Disc Ripping & Validation Portal."""

    drive_letter: str = field(default_factory=_default_drive)
    nas_base_path: str = field(default_factory=_default_nas_path)
    movies_subdir: str = "Movies"
    tv_subdir: str = "TV Shows"
    games_subdir: str = "Games"
    music_subdir: str = "Music"
    staging_dir: str = str(DEFAULT_STAGING_DIR)
    reports_dir: str = str(DEFAULT_REPORTS_DIR)
    dats_dir: str = str(DEFAULT_DATS_DIR)

    # Tool paths (auto-discovered if empty)
    makemkv_path: str = ""
    redumper_path: str = ""
    ffmpeg_path: str = ""

    # Ripping preferences
    makemkv_min_length_sec: int = 1200  # 20 min default for main movie
    english_only: bool = True
    mp3_quality: str = "320k"  # "320k" CBR or "V0" VBR
    keep_flac_archive: bool = False
    auto_rip_on_insert: bool = False
    auto_eject: bool = True
    validate_after_rip: bool = True
    redumper_retries: int = 20

    def ensure_dirs(self) -> None:
        """Create local staging, reports, and DAT directories if missing."""
        for p in (self.staging_dir, self.reports_dir, self.dats_dir):
            Path(p).mkdir(parents=True, exist_ok=True)

    def resolve_tools(self) -> dict[str, bool]:
        """Return availability status of each required CLI tool."""
        discovered = discover_tools()
        if not self.makemkv_path:
            self.makemkv_path = discovered["makemkv_path"]
        if not self.redumper_path:
            self.redumper_path = discovered["redumper_path"]
        if not self.ffmpeg_path:
            self.ffmpeg_path = discovered["ffmpeg_path"]
        return {
            "makemkv": bool(self.makemkv_path and Path(self.makemkv_path).exists()),
            "redumper": bool(self.redumper_path and Path(self.redumper_path).exists()),
            "ffmpeg": bool(self.ffmpeg_path and Path(self.ffmpeg_path).exists()),
        }


def load_config(path: Optional[Path] = None) -> PortalConfig:
    """Load configuration from disk, creating defaults if absent."""
    cfg_path = path or DEFAULT_CONFIG_PATH
    if cfg_path.exists():
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        valid_fields = {f.name for f in PortalConfig.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        cfg = PortalConfig(**filtered)
    else:
        cfg = PortalConfig()
    cfg.resolve_tools()
    cfg.ensure_dirs()
    return cfg


def save_config(cfg: PortalConfig, path: Optional[Path] = None) -> PortalConfig:
    """Persist configuration to disk."""
    cfg_path = path or DEFAULT_CONFIG_PATH
    cfg.ensure_dirs()
    cfg_path.write_text(json.dumps(asdict(cfg), indent=2), encoding="utf-8")
    return cfg
