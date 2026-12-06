"""NAS organization, Jellyfin-compliant naming, and safe file transfer."""

from __future__ import annotations

import os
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


def format_jellyfin_tv_episode_path(
    cfg: PortalConfig,
    show_name: str,
    season: int = 1,
    episode: int = 1,
) -> Path:
    """
    Build a Jellyfin-compliant TV episode destination path.

    Example:
        <NAS>/TV Shows/Cowboy Bebop/Season 01/Cowboy Bebop - S01E01.mkv
    """
    clean_show = sanitize_filename(show_name) or "TV Show"
    season_folder = f"Season {season:02d}"
    ep_file = f"{clean_show} - S{season:02d}E{episode:02d}.mkv"
    return Path(cfg.nas_base_path) / cfg.tv_subdir / clean_show / season_folder / ep_file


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


def _inherit_parent_perms(path: Path, is_dir: bool = False) -> None:
    """On POSIX, match parent folder UID/GID (e.g., Samba user 101000) and grant group rw."""
    if os.name == "nt":
        return
    try:
        ref = path.parent
        while ref != ref.parent and not ref.exists():
            ref = ref.parent
        if ref.exists():
            st = ref.stat()
            os.chown(path, st.st_uid, st.st_gid)
        os.chmod(path, 0o775 if is_dir else 0o664)
    except OSError:
        pass


def _ensure_nas_dir(dir_path: Path) -> None:
    """Create NAS directories and apply Samba-writable ownership/permissions."""
    missing: list[Path] = []
    cur = dir_path
    while cur != cur.parent and not cur.exists():
        missing.append(cur)
        cur = cur.parent
    dir_path.mkdir(parents=True, exist_ok=True)
    for p in reversed(missing):
        _inherit_parent_perms(p, is_dir=True)


def _move_or_copy_file(src_file: Path, dst_file: Path) -> None:
    """Use instant atomic rename when on the same filesystem, otherwise copy via .part and verify size."""
    _ensure_nas_dir(dst_file.parent)
    try:
        if src_file.stat().st_dev == dst_file.parent.stat().st_dev:
            os.replace(src_file, dst_file)
            _inherit_parent_perms(dst_file, is_dir=False)
            return
    except OSError:
        pass

    tmp_dst = dst_file.parent / f".{dst_file.name}.part"
    shutil.copy2(src_file, tmp_dst)
    if tmp_dst.stat().st_size != src_file.stat().st_size:
        raise IOError(f"Size mismatch transferring {src_file.name} to NAS")
    tmp_dst.replace(dst_file)
    _inherit_parent_perms(dst_file, is_dir=False)


def transfer_to_nas(src: Path, dst: Path) -> Path:
    """
    Move (same filesystem) or copy (cross-filesystem) a staged file or directory to the NAS.
    """
    if not src.exists():
        raise FileNotFoundError(f"Staging source does not exist: {src}")

    if src.is_dir():
        dst.mkdir(parents=True, exist_ok=True)
        for item in src.iterdir():
            if item.is_file():
                _move_or_copy_file(item, dst / item.name)
        return dst

    _move_or_copy_file(src, dst)
    return dst
