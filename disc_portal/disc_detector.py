"""Optical drive detection and disc type classification for Windows."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional


@dataclass
class DiscInfo:
    """Detected optical drive and inserted disc metadata."""

    drive_letter: str
    drive_name: str
    media_loaded: bool
    volume_label: str = ""
    size_bytes: int = 0
    disc_type: str = "unknown"  # uhd_bluray, bluray, dvd_video, audio_cd, game_ps1, game_ps2, game_ps3, game_xbox, game_xbox360, game_gamecube, game_wii, game_pc, data_disc
    category: str = "unknown"   # movie, game, music, data
    recommended_format: str = ""
    detected_title: str = ""
    detected_platform: str = ""
    detected_serial: str = ""
    detected_season: Optional[int] = None
    notes: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def clean_volume_label(label: str) -> str:
    """Convert an uppercase disc volume label like THE_MATRIX_UHD into 'The Matrix Uhd'."""
    if not label:
        return ""
    cleaned = label.replace("_", " ").replace("-", " ").strip()
    if cleaned.isupper():
        cleaned = cleaned.title()
    return cleaned


_TV_LABEL_RE = re.compile(
    r"^(?P<show>.+?)[ _-]+(?:S(?P<s1>\d{1,2})[ _-]*(?:D|DISC|E)?(?P<d1>\d{1,2})?|SEASON[ _-]*(?P<s2>\d{1,2})(?:[ _-]+(?:DISC|D)[ _-]*(?P<d2>\d{1,2}))?)$",
    re.IGNORECASE,
)


def parse_tv_volume_label(label: str) -> Optional[tuple[str, int, int]]:
    """
    Detect TV show name, season number, and disc number from a disc volume label.

    Examples:
        SLIDERS_S4D1 -> ('Sliders', 4, 1)
        COWBOY_BEBOP_SEASON_1_DISC_2 -> ('Cowboy Bebop', 1, 2)
    """
    if not label:
        return None
    m = _TV_LABEL_RE.match(label.strip())
    if not m:
        return None
    show = clean_volume_label(m.group("show"))
    season = int(m.group("s1") or m.group("s2") or 1)
    disc = int(m.group("d1") or m.group("d2") or 1)
    return (show, season, disc)


def parse_nintendo_disc_header(header: bytes) -> Optional[tuple[str, str, str, str]]:
    """
    Parse a GameCube or Wii disc header (first >= 96 bytes).

    Returns:
        (disc_type, platform, serial, title) or None if not GC/Wii.
    """
    if len(header) < 96:
        return None
    # Wii magic word 0x5D1C9EA3 at 0x18; GameCube magic word 0xC2339F3D at 0x1C
    is_wii = header[0x18:0x1C] == b"\x5d\x1c\x9e\xa3"
    is_gc = header[0x1C:0x20] == b"\xc2\x33\x9f\x3d"
    if not (is_wii or is_gc):
        return None

    serial = header[0x00:0x06].decode("ascii", errors="ignore").strip("\x00 ")
    raw_title = header[0x20:0x60].split(b"\x00", 1)[0]
    title = raw_title.decode("utf-8", errors="ignore").strip()
    if is_wii:
        return ("game_wii", "Wii", serial, title)
    return ("game_gamecube", "GameCube", serial, title)


def _probe_raw_disc_header(drive_id: str) -> Optional[tuple[str, str, str, str]]:
    """Attempt to read sector 0 of a raw optical device (\\\\.\\E: or /dev/sr0) to identify GC/Wii discs."""
    device_path = drive_id if drive_id.startswith("/dev/") else f"\\\\.\\{drive_id}"
    try:
        with open(device_path, "rb", buffering=0) as f:
            header = f.read(2048)
        return parse_nintendo_disc_header(header)
    except OSError:
        return None


def classify_disc_structure(
    top_level_entries: set[str],
    size_bytes: int = 0,
    system_cnf_text: str = "",
) -> tuple[str, str, str, str]:
    """
    Classify a disc from its top-level directory/file names (case-insensitive).

    Returns:
        (disc_type, category, recommended_format, notes)
    """
    upper_entries = {e.upper() for e in top_level_entries}

    # PlayStation 3
    if "PS3_GAME" in upper_entries or "PS3_DISC.SFB" in upper_entries:
        return (
            "game_ps3",
            "game",
            "ISO (Encrypted / Requires .dkey)",
            "PS3 BD-ROM detected. BW-16D1HT can read raw sectors, but PS3 discs require a disc key (.dkey/IRD) to decrypt.",
        )

    # PlayStation 1 / PlayStation 2
    if "SYSTEM.CNF" in upper_entries:
        if "BOOT2" in system_cnf_text.upper() or size_bytes > 800 * 1024 * 1024:
            return (
                "game_ps2",
                "game",
                "ISO" if size_bytes > 800 * 1024 * 1024 else "BIN/CUE",
                "PlayStation 2 game disc detected.",
            )
        return (
            "game_ps1",
            "game",
            "BIN/CUE",
            "PlayStation 1 CD-ROM detected. Redumper will preserve subchannels and LibCrypt/EDC data.",
        )

    # Original Xbox / Xbox 360
    if "DEFAULT.XEX" in upper_entries:
        return (
            "game_xbox360",
            "game",
            "ISO",
            "Xbox 360 disc detected. Requires OmniDrive firmware on BW-16D1HT for full XGD2/XGD3 security sectors.",
        )
    if "DEFAULT.XBE" in upper_entries:
        return (
            "game_xbox",
            "game",
            "ISO",
            "Original Xbox disc detected. Requires OmniDrive firmware on BW-16D1HT for full XGD1 dump.",
        )

    # Blu-ray / 4K UHD Blu-ray
    if "BDMV" in upper_entries:
        if size_bytes > 50 * 1024 * 1024 * 1024:
            return (
                "uhd_bluray",
                "movie",
                "MKV (Lossless Remux)",
                "4K UHD Blu-ray detected (>50 GB). MakeMKV with LibreDrive will produce a Jellyfin-ready lossless MKV.",
            )
        return (
            "bluray",
            "movie",
            "MKV (Lossless Remux)",
            "Blu-ray Video disc detected. MakeMKV will produce a Jellyfin-ready lossless MKV.",
        )

    # DVD Video
    if "VIDEO_TS" in upper_entries:
        return (
            "dvd_video",
            "movie",
            "MKV (Lossless Remux)",
            "DVD-Video disc detected. MakeMKV will produce a Jellyfin-ready MKV.",
        )

    # Audio CD (.cda stubs shown by Windows CDFS)
    if any(name.endswith(".CDA") for name in upper_entries):
        return (
            "audio_cd",
            "music",
            "MP3 (320kbps / V0)",
            "Audio CD detected. Tracks will be ripped accurately and encoded to high-quality MP3.",
        )

    # PC Game / Software Disc
    if "AUTORUN.INF" in upper_entries or "SETUP.EXE" in upper_entries:
        return (
            "game_pc",
            "game",
            "ISO" if size_bytes > 800 * 1024 * 1024 else "BIN/CUE",
            "PC software/game disc detected.",
        )

    return (
        "data_disc",
        "data",
        "ISO",
        "Standard data disc detected.",
    )


def query_windows_cdrom_drives() -> list[dict]:
    """Query Win32_CDROMDrive via PowerShell to list optical drives and media state."""
    ps_cmd = (
        "Get-CimInstance Win32_CDROMDrive | "
        "Select-Object Drive, Caption, MediaLoaded, VolumeName, Size | "
        "ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return []
        raw = json.loads(proc.stdout.strip())
        if isinstance(raw, dict):
            return [raw]
        if isinstance(raw, list):
            return raw
    except Exception:
        return []
    return []


def parse_linux_lsblk_drives(lsblk_json: str) -> list[dict]:
    """Parse `lsblk -b -J -o NAME,TYPE,MODEL,SIZE,LABEL,MOUNTPOINT` output for optical drives."""
    try:
        data = json.loads(lsblk_json)
    except Exception:
        return []

    drives: list[dict] = []
    for dev in data.get("blockdevices", []):
        if dev.get("type") != "rom":
            continue
        name = dev.get("name", "sr0")
        size_bytes = int(dev.get("size") or 0)
        # Note: lsblk reports 1073741312 (~1G) or 0 when no disc is inserted on some drives;
        # real discs or readable /dev/sr* will have size > 0 and/or a label/mountpoint.
        label = (dev.get("label") or "").strip()
        mountpoint = (dev.get("mountpoint") or "").strip()
        drives.append({
            "Drive": f"/dev/{name}",
            "Caption": (dev.get("model") or "Optical Drive").strip(),
            "MediaLoaded": size_bytes > 0 and size_bytes != 1073741312,
            "VolumeName": label,
            "Size": size_bytes if size_bytes != 1073741312 else 0,
            "MountPoint": mountpoint,
        })
    return drives


def query_linux_cdrom_drives() -> list[dict]:
    """Query optical drives on Linux using lsblk."""
    try:
        proc = subprocess.run(
            ["lsblk", "-b", "-J", "-o", "NAME,TYPE,MODEL,SIZE,LABEL,MOUNTPOINT"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return []
        drives = parse_linux_lsblk_drives(proc.stdout)
        # Verify physical tray/disc status via CDROM_DRIVE_STATUS ioctl (0x5326 -> 4 == CDS_DISC_OK)
        # because Linux lsblk caches the previous disc's size in headless containers.
        for d in drives:
            try:
                import fcntl  # POSIX only

                fd = os.open(d["Drive"], os.O_RDONLY | os.O_NONBLOCK)
                try:
                    status = fcntl.ioctl(fd, 0x5326)
                finally:
                    os.close(fd)
                if status != 4:
                    d["MediaLoaded"] = False
                    d["Size"] = 0
                    d["VolumeName"] = ""
                    continue
                d["MediaLoaded"] = True
            except Exception:
                pass

            if d["MediaLoaded"] and not d["VolumeName"]:
                try:
                    blk = subprocess.run(
                        ["blkid", "-o", "value", "-s", "LABEL", d["Drive"]],
                        capture_output=True,
                        text=True,
                        timeout=5,
                    )
                    if blk.returncode == 0 and blk.stdout.strip():
                        d["VolumeName"] = blk.stdout.strip()
                except Exception:
                    pass
        return drives
    except Exception:
        return []


def detect_disc(preferred_drive: Optional[str] = None) -> list[DiscInfo]:
    """Detect all optical drives (Windows or Linux) and classify any inserted disc."""
    drives = query_windows_cdrom_drives() if os.name == "nt" else query_linux_cdrom_drives()
    results: list[DiscInfo] = []

    for d in drives:
        letter = (d.get("Drive") or "").strip()
        if preferred_drive and letter.upper() != preferred_drive.upper():
            continue
        caption = (d.get("Caption") or "Optical Drive").strip()
        media_loaded = bool(d.get("MediaLoaded"))
        volume_name = (d.get("VolumeName") or "").strip()
        size_bytes = int(d.get("Size") or 0)
        mount_point = (d.get("MountPoint") or "").strip()

        info = DiscInfo(
            drive_letter=letter,
            drive_name=caption,
            media_loaded=media_loaded,
            volume_label=volume_name,
            size_bytes=size_bytes,
        )

        if media_loaded and letter:
            temp_mnt: Optional[Path] = None
            root: Optional[Path] = None
            try:
                if os.name == "nt":
                    root = Path(f"{letter}\\")
                elif mount_point:
                    root = Path(mount_point)
                else:
                    temp_mnt = Path(tempfile.mkdtemp(prefix="discprobe_"))
                    mnt = subprocess.run(
                        ["mount", "-o", "ro", letter, str(temp_mnt)],
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    if mnt.returncode != 0:
                        raise OSError("Device not mountable as ISO9660/UDF")
                    root = temp_mnt

                if not root.exists():
                    raise OSError("Device not mounted")
                entries = {p.name for p in root.iterdir()}
                sys_cnf_text = ""
                sys_cnf = root / "SYSTEM.CNF"
                if sys_cnf.is_file():
                    sys_cnf_text = sys_cnf.read_text(errors="ignore")[:512]
                disc_type, category, rec_fmt, notes = classify_disc_structure(
                    entries, size_bytes=size_bytes, system_cnf_text=sys_cnf_text
                )
                info.disc_type = disc_type
                info.category = category
                info.recommended_format = rec_fmt
                info.notes = notes
                tv_match = parse_tv_volume_label(volume_name) if category == "movie" else None
                if tv_match:
                    show_name, season_num, disc_num = tv_match
                    info.category = "tv"
                    info.detected_title = show_name
                    info.detected_season = season_num
                    info.notes = f"TV Series detected: {show_name} — Season {season_num} (Disc {disc_num})."
                else:
                    info.detected_title = clean_volume_label(volume_name)
                platform_map = {
                    "game_ps1": "PlayStation 1",
                    "game_ps2": "PlayStation 2",
                    "game_ps3": "PlayStation 3",
                    "game_xbox": "Xbox",
                    "game_xbox360": "Xbox 360",
                    "game_pc": "PC",
                }
                info.detected_platform = platform_map.get(disc_type, "")
            except OSError:
                # Raw console discs (e.g., GameCube/Wii/Xbox without Windows-readable ISO9660)
                nintendo = _probe_raw_disc_header(letter)
                if nintendo:
                    d_type, plat, serial, title = nintendo
                    info.disc_type = d_type
                    info.category = "game"
                    info.recommended_format = "ISO (Redumper / OmniDrive)"
                    info.detected_platform = plat
                    info.detected_serial = serial
                    info.detected_title = title
                    info.notes = f"{plat} disc detected: {title} ({serial})."
                else:
                    info.disc_type = "game_console_raw"
                    info.category = "game"
                    info.recommended_format = "ISO (Redumper / OmniDrive)"
                    info.notes = (
                        "Raw console media detected (e.g., GameCube/Wii/Xbox). "
                        "Redumper will auto-detect the system and title during dump."
                    )
            finally:
                if temp_mnt is not None:
                    subprocess.run(["umount", str(temp_mnt)], capture_output=True, timeout=5)
                    try:
                        temp_mnt.rmdir()
                    except OSError:
                        pass

        results.append(info)

    return results
