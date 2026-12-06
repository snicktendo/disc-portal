"""Background ripping and sector validation job runner."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .config import PortalConfig
from .inventory import InventoryItem, add_or_update_item
from .nas_organizer import (
    format_game_path,
    format_jellyfin_movie_path,
    format_jellyfin_tv_episode_path,
    format_music_dir,
    sanitize_filename,
    transfer_to_nas,
)
from .validator import (
    ValidationReport,
    compute_file_hashes,
    create_report_id,
    match_redump_dat,
    parse_redumper_log,
    save_validation_report,
    scan_raw_device_sectors,
)


@dataclass
class RipJob:
    """Represents a single ripping or validation job."""

    job_id: str
    job_type: str  # "movie", "game", "music", "validate"
    title: str
    drive_letter: str
    status: str = "queued"  # queued, running, completed, failed
    progress: float = 0.0
    created_at: str = ""
    finished_at: str = ""
    destination: str = ""
    report_id: str = ""
    error: str = ""
    logs: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


_REDUMPER_PLATFORM_MAP = {
    "WII": "Wii",
    "GC": "GameCube",
    "GAMECUBE": "GameCube",
    "PSX": "PlayStation 1",
    "PS1": "PlayStation 1",
    "PS2": "PlayStation 2",
    "PS3": "PlayStation 3",
    "XBOX": "Xbox",
    "XBOX360": "Xbox 360",
    "SATURN": "Sega Saturn",
    "SEGACD": "Sega CD",
    "3DO": "3DO",
    "PC": "PC",
}


def parse_redumper_info(log_text: str) -> dict[str, str]:
    """Extract detected platform, serial, and title from Redumper's *** INFO block."""
    info: dict[str, str] = {}
    m_sys = re.search(r"^\s*([A-Z0-9_]+)\s+\[[^\]]+\]:\s*$", log_text, re.MULTILINE)
    if m_sys:
        raw_sys = m_sys.group(1).upper()
        info["platform"] = _REDUMPER_PLATFORM_MAP.get(raw_sys, raw_sys.title())
    m_serial = re.search(r"^\s*serial:\s*(.+?)\s*$", log_text, re.MULTILINE)
    if m_serial:
        info["serial"] = m_serial.group(1).strip()
    m_title = re.search(r"^\s*title:\s*(.+?)\s*$", log_text, re.MULTILINE)
    if m_title:
        info["title"] = m_title.group(1).strip()
    return info


LANGUAGE_PRESETS = {
    "english": "-sel:all,+sel:audio&(eng|nolang),+sel:subtitle&(eng|nolang),-sel:mvcvideo",
    "anime": "-sel:all,+sel:audio&(eng|jpn|nolang),+sel:subtitle&(eng|nolang),-sel:mvcvideo",
    "all": "+sel:all,-sel:mvcvideo",
}


def apply_makemkv_selection(selection_string: str, settings_path: Optional[Path] = None) -> Path:
    """Persist app_DefaultSelectionString in MakeMKV's settings.conf while preserving other keys."""
    cfg_file = settings_path or (Path.home() / ".MakeMKV" / "settings.conf")
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    lines = cfg_file.read_text(encoding="utf-8").splitlines() if cfg_file.exists() else []
    new_line = f'app_DefaultSelectionString = "{selection_string}"'
    updated = False
    out_lines: list[str] = []
    for line in lines:
        if line.strip().startswith("app_DefaultSelectionString"):
            out_lines.append(new_line)
            updated = True
        else:
            out_lines.append(line)
    if not updated:
        out_lines.append(new_line)
    cfg_file.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return cfg_file


def parse_makemkv_info_tracks(info_output: str) -> list[dict]:
    """Parse TINFO and SINFO lines from `makemkvcon -r info` into title & language summaries."""
    titles: dict[int, dict] = {}
    streams: dict[tuple[int, int], dict] = {}

    for line in info_output.splitlines():
        if line.startswith("TINFO:"):
            parts = line[6:].split(",", 3)
            if len(parts) == 4:
                tid, attr_id, _, val = parts
                tid_i = int(tid)
                t = titles.setdefault(tid_i, {"title_id": tid_i, "duration": "", "audio": [], "subtitles": []})
                if attr_id == "9":
                    t["duration"] = val.strip('"')
        elif line.startswith("SINFO:"):
            parts = line[6:].split(",", 4)
            if len(parts) == 5:
                tid, sid, attr_id, _, val = parts
                key = (int(tid), int(sid))
                s = streams.setdefault(key, {"type": "", "lang": ""})
                val_clean = val.strip('"')
                if attr_id == "1":
                    s["type"] = val_clean.lower()
                elif attr_id == "3":
                    s["lang"] = val_clean.lower()

    for (tid, _), s in sorted(streams.items()):
        t = titles.setdefault(tid, {"title_id": tid, "duration": "", "audio": [], "subtitles": []})
        lang = s["lang"] or "und"
        if "audio" in s["type"] and lang not in t["audio"]:
            t["audio"].append(lang)
        elif "subtitle" in s["type"] and lang not in t["subtitles"]:
            t["subtitles"].append(lang)

    return [titles[k] for k in sorted(titles)]


def eject_drive(drive_id: str) -> bool:
    """Eject the optical drive tray on Linux (/dev/sr*) or Windows (E:)."""
    if not drive_id:
        return False
    if os.name == "nt":
        letter = drive_id.rstrip("\\")
        ps_cmd = (
            f"(New-Object -ComObject Shell.Application).Namespace(17)"
            f".ParseName('{letter}').InvokeVerb('Eject')"
        )
        res = subprocess.run(["powershell", "-NoProfile", "-Command", ps_cmd], capture_output=True, timeout=10)
        return res.returncode == 0
    try:
        import fcntl

        fd = os.open(drive_id, os.O_RDONLY | os.O_NONBLOCK)
        try:
            fcntl.ioctl(fd, 0x5309)  # CDROMEJECT
            return True
        finally:
            os.close(fd)
    except Exception:
        res = subprocess.run(["eject", drive_id], capture_output=True, timeout=10)
        return res.returncode == 0


def build_makemkv_english_profile(profile_path: Path) -> Path:
    """Write a MakeMKV XML profile that keeps only English (and untagged) audio/subtitles."""
    xml_content = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<profile>\n"
        '    <name lang="eng">English Audio and Subtitles Only</name>\n'
        '    <profileSettings app_DefaultSelectionString="'
        '-sel:all,+sel:audio&amp;(eng|nolang),+sel:subtitle&amp;(eng|nolang),+sel:mvcvideo,+sel:attachment" />\n'
        "</profile>\n"
    )
    profile_path.write_text(xml_content, encoding="utf-8")
    return profile_path


class JobManager:
    """Thread-safe manager for background ripping and sector validation jobs."""

    def __init__(self) -> None:
        self._jobs: dict[str, RipJob] = {}
        self._lock = threading.Lock()

    def list_jobs(self) -> list[dict]:
        with self._lock:
            return [j.to_dict() for j in reversed(list(self._jobs.values()))]

    def get_job(self, job_id: str) -> Optional[dict]:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.to_dict() if job else None

    def _log(self, job: RipJob, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        with self._lock:
            job.logs.append(f"[{ts}] {message}")
            if len(job.logs) > 500:
                job.logs = job.logs[-500:]

    def _update(self, job: RipJob, **kwargs) -> None:
        with self._lock:
            for k, v in kwargs.items():
                setattr(job, k, v)

    def start_rip_job(
        self,
        cfg: PortalConfig,
        job_type: str,
        title: str,
        drive_letter: str,
        year: Optional[int] = None,
        platform: str = "Console",
        artist: str = "Unknown Artist",
        album: str = "",
        drive_model: str = "ASUS BW-16D1HT",
        disc_type: str = "unknown",
        size_bytes: int = 0,
        language_mode: Optional[str] = None,
        season: int = 1,
        start_episode: int = 1,
    ) -> RipJob:
        job = RipJob(
            job_id=uuid.uuid4().hex[:10],
            job_type=job_type,
            title=title,
            drive_letter=drive_letter,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        with self._lock:
            self._jobs[job.job_id] = job

        t = threading.Thread(
            target=self._run_job,
            args=(cfg, job, year, platform, artist, album or title, drive_model, disc_type, size_bytes, language_mode, season, start_episode),
            daemon=True,
        )
        t.start()
        return job

    def _run_subprocess_streamed(self, job: RipJob, cmd: list[str], cwd: Optional[Path] = None) -> tuple[int, str]:
        self._log(job, f"Executing: {' '.join(cmd)}")
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd) if cwd else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
        )
        collected: list[str] = []
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip()
            if not line:
                continue
            collected.append(line)
            self._log(job, line)
            # Parse MakeMKV PRGV progress: PRGV:current,total,max
            if line.startswith("PRGV:"):
                parts = line[5:].split(",")
                if len(parts) >= 3:
                    try:
                        cur, _, max_v = int(parts[0]), int(parts[1]), int(parts[2])
                        if max_v > 0:
                            self._update(job, progress=round(min(95.0, (cur / max_v) * 95.0), 1))
                    except ValueError:
                        pass
            else:
                pct = re.search(r"(\d{1,3}(?:\.\d+)?)\s*%", line)
                if pct:
                    try:
                        self._update(job, progress=round(min(95.0, float(pct.group(1))), 1))
                    except ValueError:
                        pass

        rc = proc.wait()
        return rc, "\n".join(collected)

    def _run_job(
        self,
        cfg: PortalConfig,
        job: RipJob,
        year: Optional[int],
        platform: str,
        artist: str,
        album: str,
        drive_model: str,
        disc_type: str,
        size_bytes: int,
        language_mode: Optional[str] = None,
        season: int = 1,
        start_episode: int = 1,
    ) -> None:
        self._update(job, status="running", progress=1.0)
        staging = Path(cfg.staging_dir) / job.job_id
        staging.mkdir(parents=True, exist_ok=True)

        try:
            if job.job_type == "movie":
                self._rip_movie(cfg, job, staging, year, language_mode=language_mode)
            elif job.job_type == "tv":
                self._rip_tv(cfg, job, staging, season=season, start_episode=start_episode, language_mode=language_mode)
            elif job.job_type == "game":
                self._rip_game(cfg, job, staging, platform, drive_model, disc_type)
            elif job.job_type == "music":
                self._rip_music(cfg, job, staging, artist, album, year)
            elif job.job_type == "validate":
                self._validate_disc(cfg, job, staging, drive_model, disc_type, size_bytes)
            else:
                raise ValueError(f"Unsupported job type: {job.job_type}")

            self._update(
                job,
                status="completed",
                progress=100.0,
                finished_at=datetime.now(timezone.utc).isoformat(),
            )
            if job.job_type in {"movie", "tv", "game", "music"} and job.destination:
                dest_path = Path(job.destination)
                out_size = 0
                if dest_path.is_file():
                    out_size = dest_path.stat().st_size
                elif dest_path.is_dir():
                    out_size = sum(f.stat().st_size for f in dest_path.rglob("*") if f.is_file())
                fmt_map = {"movie": "MKV", "tv": "MKV", "game": "ISO/BIN", "music": "MP3"}
                add_or_update_item(
                    InventoryItem(
                        item_id=job.job_id,
                        title=job.title,
                        category=job.job_type,
                        ripped_at=job.finished_at,
                        destination=job.destination,
                        file_format=fmt_map.get(job.job_type, ""),
                        platform=platform if job.job_type == "game" else "",
                        year=year,
                        artist=artist if job.job_type == "music" else "",
                        album=album if job.job_type == "music" else "",
                        size_bytes=out_size,
                        validated=bool(job.report_id),
                        report_id=job.report_id,
                    )
                )
            self._log(job, "Job completed successfully.")
            if cfg.auto_eject:
                if eject_drive(job.drive_letter):
                    self._log(job, f"Ejected drive {job.drive_letter}.")
                else:
                    self._log(job, f"Note: Could not auto-eject {job.drive_letter}.")
        except Exception as exc:
            self._log(job, f"ERROR: {exc}")
            self._update(
                job,
                status="failed",
                error=str(exc),
                finished_at=datetime.now(timezone.utc).isoformat(),
            )
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)

    def _rip_movie(
        self,
        cfg: PortalConfig,
        job: RipJob,
        staging: Path,
        year: Optional[int],
        language_mode: Optional[str] = None,
    ) -> None:
        if not cfg.makemkv_path or not Path(cfg.makemkv_path).exists():
            raise FileNotFoundError(
                "MakeMKV (makemkvcon64.exe) not found. Install MakeMKV or set its path in Settings."
            )

        mode = language_mode or ("english" if cfg.english_only else "all")
        sel_str = LANGUAGE_PRESETS.get(mode, LANGUAGE_PRESETS["english"])
        apply_makemkv_selection(sel_str)
        self._log(job, f"Applying MakeMKV language preset '{mode}': {sel_str}")

        cmd = [
            cfg.makemkv_path,
            "-r",
            "--progress=-same",
            f"--minlength={cfg.makemkv_min_length_sec}",
        ]
        if mode == "english":
            prof = build_makemkv_english_profile(staging / "english_only.mmcp.xml")
            cmd.append(f"--profile={prof}")
        cmd.extend([
            "mkv",
            f"dev:{job.drive_letter}",
            "all",
            str(staging),
        ])
        rc, _ = self._run_subprocess_streamed(job, cmd)
        if rc != 0:
            raise RuntimeError(f"MakeMKV exited with code {rc}")

        mkvs = sorted(staging.glob("*.mkv"), key=lambda p: p.stat().st_size, reverse=True)
        if not mkvs:
            raise RuntimeError("MakeMKV completed but produced no .mkv files.")

        main_mkv = mkvs[0]
        dst = format_jellyfin_movie_path(cfg, job.title, year=year)
        self._log(job, f"Transferring {main_mkv.name} -> {dst}")
        transfer_to_nas(main_mkv, dst)
        self._update(job, destination=str(dst))

    def _rip_tv(
        self,
        cfg: PortalConfig,
        job: RipJob,
        staging: Path,
        season: int = 1,
        start_episode: int = 1,
        min_episode_sec: int = 900,
        language_mode: Optional[str] = None,
    ) -> None:
        if not cfg.makemkv_path or not Path(cfg.makemkv_path).exists():
            raise FileNotFoundError(
                "MakeMKV (makemkvcon64.exe) not found. Install MakeMKV or set its path in Settings."
            )

        mode = language_mode or ("english" if cfg.english_only else "all")
        sel_str = LANGUAGE_PRESETS.get(mode, LANGUAGE_PRESETS["english"])
        apply_makemkv_selection(sel_str)
        self._log(job, f"TV Series mode: Season {season}, starting at Episode {start_episode} (preset '{mode}').")

        cmd = [
            cfg.makemkv_path,
            "-r",
            "--progress=-same",
            f"--minlength={min_episode_sec}",
            "mkv",
            f"dev:{job.drive_letter}",
            "all",
            str(staging),
        ]
        rc, _ = self._run_subprocess_streamed(job, cmd)
        if rc != 0:
            raise RuntimeError(f"MakeMKV exited with code {rc}")

        mkvs = sorted(staging.glob("*.mkv"), key=lambda p: p.name)
        if not mkvs:
            raise RuntimeError("MakeMKV completed but produced no .mkv episode files.")

        # Skip combined "Play All" title if multiple individual episodes exist and one file is >2.5x median size
        if len(mkvs) >= 3:
            sizes = sorted(p.stat().st_size for p in mkvs)
            median_size = sizes[len(sizes) // 2]
            filtered = [p for p in mkvs if p.stat().st_size <= median_size * 2.5]
            if len(filtered) >= 2:
                for skipped in set(mkvs) - set(filtered):
                    self._log(job, f"Skipping combined 'Play All' title: {skipped.name}")
                mkvs = filtered

        season_dir: Optional[Path] = None
        for idx, ep_mkv in enumerate(mkvs):
            ep_num = start_episode + idx
            dst = format_jellyfin_tv_episode_path(cfg, job.title, season=season, episode=ep_num)
            season_dir = dst.parent
            self._log(job, f"Transferring {ep_mkv.name} -> {dst.name}")
            transfer_to_nas(ep_mkv, dst)

        if season_dir:
            self._update(job, destination=str(season_dir))

    def _rip_game(
        self,
        cfg: PortalConfig,
        job: RipJob,
        staging: Path,
        platform: str,
        drive_model: str,
        disc_type: str,
    ) -> None:
        if not cfg.redumper_path or not Path(cfg.redumper_path).exists():
            raise FileNotFoundError(
                "Redumper (redumper.exe) not found. Place redumper.exe in tools/ or set its path in Settings."
            )

        clean_name = sanitize_filename(job.title)
        cmd = [
            cfg.redumper_path,
            f"--drive={job.drive_letter}",
            f"--image-path={staging}",
            f"--image-name={clean_name}",
            f"--retries={cfg.redumper_retries}",
        ]
        rc, log_output = self._run_subprocess_streamed(job, cmd)
        if rc != 0:
            raise RuntimeError(f"Redumper exited with code {rc}")

        detected = parse_redumper_info(log_output)
        if detected.get("platform") and platform in {"Console", "Auto", ""}:
            platform = detected["platform"]
            self._log(job, f"Auto-detected system: {platform}")
        if detected.get("title") and job.title in {"Auto", "Disc Backup", ""}:
            new_title = detected["title"]
            self._update(job, title=new_title)
            self._log(job, f"Auto-detected title: {new_title}")

        # Determine primary extension (.iso or .cue/.bin)
        isos = list(staging.glob("*.iso"))
        cues = list(staging.glob("*.cue"))
        keep_exts = {".iso", ".bin", ".cue", ".sub", ".img", ".ccd", ".log", ".txt"}
        if isos:
            dst = format_game_path(cfg, job.title, platform, ".iso")
            if isos[0].name != dst.name and len(isos) == 1:
                renamed_iso = staging / dst.name
                isos[0].rename(renamed_iso)
                isos = [renamed_iso]
            self._log(job, f"Transferring game image to NAS -> {dst.parent}")
            for item in staging.iterdir():
                if item.is_file() and item.suffix.lower() in keep_exts:
                    transfer_to_nas(item, dst.parent / item.name)
            self._update(job, destination=str(dst.parent), progress=97.0)
            primary_file = isos[0]
        elif cues:
            dst = format_game_path(cfg, job.title, platform, ".cue")
            self._log(job, f"Transferring BIN/CUE set to NAS -> {dst.parent}")
            for item in staging.iterdir():
                if item.is_file() and item.suffix.lower() in keep_exts:
                    transfer_to_nas(item, dst.parent / item.name)
            self._update(job, destination=str(dst.parent), progress=97.0)
            primary_file = next(staging.glob("*.bin"), cues[0])
        else:
            raise RuntimeError("Redumper completed but no .iso or .cue/.bin output was found.")

        if cfg.validate_after_rip:
            self._log(job, "Computing hashes and generating Sector Validation Certificate...")
            c2_errs, read_errs = parse_redumper_log(log_output)
            hashes = compute_file_hashes(primary_file)
            redump_match = match_redump_dat(
                Path(cfg.dats_dir), sha1=hashes["sha1"], md5=hashes["md5"], crc32=hashes["crc32"]
            )
            sectors = primary_file.stat().st_size // 2048
            report = ValidationReport(
                report_id=create_report_id(job.title),
                created_at=datetime.now(timezone.utc).isoformat(),
                drive_model=drive_model,
                drive_letter=job.drive_letter,
                disc_title=job.title,
                disc_type=disc_type,
                method="redumper",
                total_sectors=sectors,
                sectors_verified=sectors,
                c2_errors=c2_errs,
                read_errors=read_errs,
                total_bytes=primary_file.stat().st_size,
                crc32=hashes["crc32"],
                md5=hashes["md5"],
                sha1=hashes["sha1"],
                sha256=hashes["sha256"],
                redump_match=redump_match,
                passed=(c2_errs == 0 and read_errs == 0),
                notes="Validated during Redumper archival dump.",
            )
            save_validation_report(report, Path(cfg.reports_dir))
            self._update(job, report_id=report.report_id)
            self._log(job, f"Validation certificate saved: {report.report_id}")

    def _rip_music(
        self,
        cfg: PortalConfig,
        job: RipJob,
        staging: Path,
        artist: str,
        album: str,
        year: Optional[int],
    ) -> None:
        if not cfg.ffmpeg_path or not Path(cfg.ffmpeg_path).exists():
            raise FileNotFoundError("FFmpeg not found. Install FFmpeg or set its path in Settings.")

        # If redumper is available, use it to extract accurate audio tracks first; otherwise look for WAV/CDA
        if cfg.redumper_path and Path(cfg.redumper_path).exists():
            cmd = [
                cfg.redumper_path,
                f"--drive={job.drive_letter}",
                f"--image-path={staging}",
                f"--image-name={sanitize_filename(album)}",
                f"--retries={cfg.redumper_retries}",
            ]
            rc, _ = self._run_subprocess_streamed(job, cmd)
            if rc != 0:
                raise RuntimeError(f"Redumper audio extraction exited with code {rc}")

        mp3_out_dir = staging / "mp3"
        mp3_out_dir.mkdir(parents=True, exist_ok=True)
        bitrate_args = ["-q:a", "0"] if cfg.mp3_quality.upper() == "V0" else ["-b:a", "320k"]

        audio_sources = sorted(staging.glob("*.wav")) or sorted(staging.glob("*.bin"))
        if not audio_sources and os.name == "nt":
            # Fallback: try direct CDA tracks from Windows drive
            drive_root = Path(f"{job.drive_letter}\\")
            audio_sources = sorted(drive_root.glob("*.cda"))

        if not audio_sources:
            raise RuntimeError("No audio tracks found to encode.")

        for idx, src in enumerate(audio_sources, start=1):
            out_mp3 = mp3_out_dir / f"{idx:02d} - {sanitize_filename(album)}.mp3"
            ff_cmd = [
                cfg.ffmpeg_path,
                "-y",
            ]
            if src.suffix.lower() == ".bin":
                ff_cmd.extend(["-f", "s16le", "-ar", "44100", "-ac", "2"])
            ff_cmd.extend([
                "-i", str(src),
                "-codec:a", "libmp3lame",
                *bitrate_args,
                "-metadata", f"artist={artist}",
                "-metadata", f"album={album}",
                "-metadata", f"track={idx}",
            ])
            if year:
                ff_cmd.extend(["-metadata", f"date={year}"])
            ff_cmd.append(str(out_mp3))
            rc, _ = self._run_subprocess_streamed(job, ff_cmd)
            if rc != 0:
                raise RuntimeError(f"FFmpeg failed encoding track {idx}")

        dst_dir = format_music_dir(cfg, artist, album, year=year)
        self._log(job, f"Transferring MP3 album -> {dst_dir}")
        transfer_to_nas(mp3_out_dir, dst_dir)
        self._update(job, destination=str(dst_dir))

    def _validate_disc(
        self,
        cfg: PortalConfig,
        job: RipJob,
        staging: Path,
        drive_model: str,
        disc_type: str,
        size_bytes: int,
    ) -> None:
        # Prefer Redumper if available, otherwise perform built-in raw Windows sector scan
        if cfg.redumper_path and Path(cfg.redumper_path).exists():
            clean_name = sanitize_filename(job.title)
            cmd = [
                cfg.redumper_path,
                f"--drive={job.drive_letter}",
                f"--image-path={staging}",
                f"--image-name={clean_name}",
                f"--retries={cfg.redumper_retries}",
            ]
            rc, log_output = self._run_subprocess_streamed(job, cmd)
            c2_errs, read_errs = parse_redumper_log(log_output)
            primary = next(staging.glob("*.iso"), None) or next(staging.glob("*.bin"), None)
            if not primary:
                raise RuntimeError(f"Redumper validation failed (exit {rc}) with no image output.")
            hashes = compute_file_hashes(primary)
            sectors = primary.stat().st_size // 2048
            redump_match = match_redump_dat(
                Path(cfg.dats_dir), sha1=hashes["sha1"], md5=hashes["md5"], crc32=hashes["crc32"]
            )
            report = ValidationReport(
                report_id=create_report_id(job.title),
                created_at=datetime.now(timezone.utc).isoformat(),
                drive_model=drive_model,
                drive_letter=job.drive_letter,
                disc_title=job.title,
                disc_type=disc_type,
                method="redumper",
                total_sectors=sectors,
                sectors_verified=sectors,
                c2_errors=c2_errs,
                read_errors=read_errs,
                total_bytes=primary.stat().st_size,
                crc32=hashes["crc32"],
                md5=hashes["md5"],
                sha1=hashes["sha1"],
                sha256=hashes["sha256"],
                redump_match=redump_match,
                passed=(rc == 0 and c2_errs == 0 and read_errs == 0),
                notes="Full sector-level archival verification via Redumper.",
            )
        else:
            device_path = job.drive_letter if job.drive_letter.startswith("/dev/") else f"\\\\.\\{job.drive_letter}"
            self._log(job, f"Starting raw sector scan on {device_path} ...")

            def on_prog(cur: int, total: int) -> None:
                if total > 0:
                    self._update(job, progress=round(min(98.0, (cur / total) * 98.0), 1))

            scan = scan_raw_device_sectors(device_path, total_bytes_hint=size_bytes, progress_cb=on_prog)
            redump_match = match_redump_dat(
                Path(cfg.dats_dir), sha1=scan["sha1"], md5=scan["md5"], crc32=scan["crc32"]
            )
            report = ValidationReport(
                report_id=create_report_id(job.title),
                created_at=datetime.now(timezone.utc).isoformat(),
                drive_model=drive_model,
                drive_letter=job.drive_letter,
                disc_title=job.title,
                disc_type=disc_type,
                method="raw_sector_scan",
                total_sectors=scan["total_sectors"],
                sectors_verified=scan["sectors_verified"],
                bad_sectors=scan["bad_sectors"],
                read_errors=scan["read_errors"],
                total_bytes=scan["total_bytes"],
                crc32=scan["crc32"],
                md5=scan["md5"],
                sha1=scan["sha1"],
                sha256=scan["sha256"],
                redump_match=redump_match,
                passed=(len(scan["bad_sectors"]) == 0 and scan["sectors_verified"] > 0),
                notes="Full sequential LBA sector read verification.",
            )

        save_validation_report(report, Path(cfg.reports_dir))
        self._update(job, report_id=report.report_id, destination=str(Path(cfg.reports_dir) / f"{report.report_id}.html"))
        self._log(job, f"Validation complete. Passed={report.passed}. Report ID: {report.report_id}")
