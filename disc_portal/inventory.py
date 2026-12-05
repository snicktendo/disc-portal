"""Persistent ripped media inventory & NAS library scanner for DiscPortal and Home Assistant."""

from __future__ import annotations

import csv
import io
import json
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .config import BASE_DIR, PortalConfig

DEFAULT_INVENTORY_PATH = BASE_DIR / "inventory.json"


@dataclass
class InventoryItem:
    """Represents a single ripped movie, game, or music album."""

    item_id: str
    title: str
    category: str  # "movie", "game", "music"
    ripped_at: str
    destination: str
    file_format: str = ""
    platform: str = ""
    year: Optional[int] = None
    artist: str = ""
    album: str = ""
    size_bytes: int = 0
    validated: bool = False
    report_id: str = ""
    notes: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def load_inventory(path: Optional[Path] = None) -> list[InventoryItem]:
    """Load inventory items from disk."""
    inv_path = path or DEFAULT_INVENTORY_PATH
    if not inv_path.exists():
        return []
    try:
        raw = json.loads(inv_path.read_text(encoding="utf-8"))
        valid_fields = {f.name for f in InventoryItem.__dataclass_fields__.values()}
        return [
            InventoryItem(**{k: v for k, v in row.items() if k in valid_fields})
            for row in raw
            if isinstance(row, dict)
        ]
    except Exception:
        return []


def save_inventory(items: list[InventoryItem], path: Optional[Path] = None) -> None:
    """Persist inventory items to disk."""
    inv_path = path or DEFAULT_INVENTORY_PATH
    inv_path.write_text(json.dumps([i.to_dict() for i in items], indent=2), encoding="utf-8")


def add_or_update_item(item: InventoryItem, path: Optional[Path] = None) -> InventoryItem:
    """Insert or update an inventory item (deduplicated by destination path)."""
    items = load_inventory(path)
    for idx, existing in enumerate(items):
        if existing.destination and existing.destination == item.destination:
            item.item_id = existing.item_id
            items[idx] = item
            save_inventory(items, path)
            return item
    items.insert(0, item)
    save_inventory(items, path)
    return item


def delete_item(item_id: str, path: Optional[Path] = None) -> bool:
    """Remove an inventory item by ID."""
    items = load_inventory(path)
    filtered = [i for i in items if i.item_id != item_id]
    if len(filtered) == len(items):
        return False
    save_inventory(filtered, path)
    return True


def _dir_size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    total = 0
    for f in p.rglob("*"):
        if f.is_file():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return total


def sync_inventory_from_nas(cfg: PortalConfig, path: Optional[Path] = None) -> list[InventoryItem]:
    """Scan NAS Movies, Games, and Music folders and add any unrecorded items."""
    nas = Path(cfg.nas_base_path)
    if not nas.exists():
        return load_inventory(path)

    existing_by_dest = {i.destination: i for i in load_inventory(path) if i.destination}
    now_iso = datetime.now(timezone.utc).isoformat()

    # 1. Movies
    movies_dir = nas / cfg.movies_subdir
    if movies_dir.is_dir():
        for mkv in movies_dir.rglob("*.mkv"):
            if mkv.name.startswith("."):
                continue
            dest = str(mkv)
            if dest not in existing_by_dest:
                add_or_update_item(
                    InventoryItem(
                        item_id=uuid.uuid4().hex[:10],
                        title=mkv.stem,
                        category="movie",
                        ripped_at=datetime.fromtimestamp(mkv.stat().st_mtime, tz=timezone.utc).isoformat(),
                        destination=dest,
                        file_format="MKV",
                        size_bytes=mkv.stat().st_size,
                    ),
                    path=path,
                )

    # 1b. TV Shows
    tv_dir = nas / cfg.tv_subdir
    if tv_dir.is_dir():
        for mkv in tv_dir.rglob("*.mkv"):
            if mkv.name.startswith("."):
                continue
            dest = str(mkv)
            if dest not in existing_by_dest:
                add_or_update_item(
                    InventoryItem(
                        item_id=uuid.uuid4().hex[:10],
                        title=mkv.stem,
                        category="tv",
                        ripped_at=datetime.fromtimestamp(mkv.stat().st_mtime, tz=timezone.utc).isoformat(),
                        destination=dest,
                        file_format="MKV",
                        size_bytes=mkv.stat().st_size,
                    ),
                    path=path,
                )

    # 2. Games (<NAS>/Games/<Platform>/<Title>/)
    games_dir = nas / cfg.games_subdir
    if games_dir.is_dir():
        for plat_dir in games_dir.iterdir():
            if not plat_dir.is_dir() or plat_dir.name.startswith("."):
                continue
            for game_dir in plat_dir.iterdir():
                if not game_dir.is_dir() or game_dir.name.startswith("."):
                    continue
                dest = str(game_dir)
                if dest not in existing_by_dest:
                    has_iso = any(game_dir.glob("*.iso"))
                    fmt = "ISO" if has_iso else ("BIN/CUE" if any(game_dir.glob("*.cue")) else "DISC")
                    add_or_update_item(
                        InventoryItem(
                            item_id=uuid.uuid4().hex[:10],
                            title=game_dir.name,
                            category="game",
                            platform=plat_dir.name,
                            ripped_at=now_iso,
                            destination=dest,
                            file_format=fmt,
                            size_bytes=_dir_size(game_dir),
                        ),
                        path=path,
                    )

    # 3. Music (<NAS>/Music/<Artist>/<Album>/)
    music_dir = nas / cfg.music_subdir
    if music_dir.is_dir():
        for artist_dir in music_dir.iterdir():
            if not artist_dir.is_dir() or artist_dir.name.startswith("."):
                continue
            for album_dir in artist_dir.iterdir():
                if not album_dir.is_dir() or album_dir.name.startswith("."):
                    continue
                dest = str(album_dir)
                if dest not in existing_by_dest:
                    has_mp3 = any(album_dir.glob("*.mp3"))
                    fmt = "MP3" if has_mp3 else ("M4A" if any(album_dir.glob("*.m4a")) else "AUDIO")
                    add_or_update_item(
                        InventoryItem(
                            item_id=uuid.uuid4().hex[:10],
                            title=f"{artist_dir.name} - {album_dir.name}",
                            category="music",
                            artist=artist_dir.name,
                            album=album_dir.name,
                            ripped_at=now_iso,
                            destination=dest,
                            file_format=fmt,
                            size_bytes=_dir_size(album_dir),
                        ),
                        path=path,
                    )

    return load_inventory(path)


def inventory_summary(items: list[InventoryItem]) -> dict:
    """Build Home Assistant-friendly summary counts + full item list."""
    return {
        "total": len(items),
        "movies": sum(1 for i in items if i.category == "movie"),
        "tv": sum(1 for i in items if i.category == "tv"),
        "games": sum(1 for i in items if i.category == "game"),
        "music": sum(1 for i in items if i.category == "music"),
        "validated": sum(1 for i in items if i.validated),
        "total_bytes": sum(i.size_bytes for i in items),
        "items": [i.to_dict() for i in items],
    }


def export_inventory_csv(items: list[InventoryItem]) -> str:
    """Serialize inventory items as CSV."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["title", "category", "platform", "year", "artist", "album", "format", "size_bytes", "validated", "report_id", "ripped_at", "destination", "notes"])
    for i in items:
        writer.writerow([i.title, i.category, i.platform, i.year or "", i.artist, i.album, i.file_format, i.size_bytes, i.validated, i.report_id, i.ripped_at, i.destination, i.notes])
    return buf.getvalue()
