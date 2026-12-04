"""NAS organization, Jellyfin-compliant naming, and safe file transfer."""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Optional

from .config import PortalConfig


_INVALID_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_filename(name: str) -> str:
    """Remove characters illegal on Windows/SMB/NAS filesystems."""
    cleaned = _INVALID_CHARS_RE.sub("", name).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned or "Untitled"


def format_jellyfin_movie_path(
    cfg: PortalConfig,
    title: str,
    year: Optional[int] = None,
    edition: str = "",
) -> Path:
    """
    Build a Jellyfin-compliant movie destination directory and filename.

    Example:
        <NAS>/Movies/The Matrix (1999)/The Matrix (1999).mkv
    """
    clean_title = sanitize_filename(title)
    folder_name = f"{clean_title} ({year})" if year else clean_title
    file_stem = folder_name
    if edition:
        file_stem = f"{folder_name} - [{sanitize_filename(edition)}]"
    return Path(cfg.nas_base_path) / cfg.movies_subdir / folder_name / f"{file_stem}.mkv"


def format_game_path(
    cfg: PortalConfig,
    title: str,
    platform: str,
    extension: str = ".iso",
) -> Path:
    """
    Build a game preservation destination path.

    Example:
        <NAS>/Games/PlayStation 2/Shadow of the Colossus/Shadow of the Colossus.iso
    """
    clean_title = sanitize_filename(title)
    clean_platform = sanitize_filename(platform) or "Console"
    ext = extension if extension.startswith(".") else f".{extension}"
    return Path(cfg.nas_base_path) / cfg.games_subdir / clean_platform / clean_title / f"{clean_title}{ext}"


def format_music_dir(
    cfg: PortalConfig,
    artist: str,
    album: str,
    year: Optional[int] = None,
) -> Path:
    """
    Build a Jellyfin/music-server-compliant album folder path.

    Example:
        <NAS>/Music/Daft Punk/Discovery (2001)/
    """
    clean_artist = sanitize_filename(artist) or "Unknown Artist"
    clean_album = sanitize_filename(album) or "Unknown Album"
    album_folder = f"{clean_album} ({year})" if year else clean_album
    return Path(cfg.nas_base_path) / cfg.music_subdir / clean_artist / album_folder


def transfer_to_nas(src: Path, dst: Path) -> Path:
    """
    Copy a staged file or directory to the NAS and verify size before returning.
    """
    if not src.exists():
        raise FileNotFoundError(f"Staging source does not exist: {src}")

    if src.is_dir():
        dst.mkdir(parents=True, exist_ok=True)
        for item in src.iterdir():
            target = dst / item.name
            if item.is_file():
                tmp_target = dst / f".{item.name}.part"
                shutil.copy2(item, tmp_target)
                if tmp_target.stat().st_size != item.stat().st_size:
                    raise IOError(f"Size mismatch transferring {item.name} to NAS")
                tmp_target.replace(target)
        return dst

    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_dst = dst.parent / f".{dst.name}.part"
    shutil.copy2(src, tmp_dst)
    if tmp_dst.stat().st_size != src.stat().st_size:
        raise IOError(f"Size mismatch transferring {src.name} to NAS")
    tmp_dst.replace(dst)
    return dst
