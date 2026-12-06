"""Unit and API tests for Disc Preservation & Ripping Portal."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from disc_portal.app import app
from disc_portal.config import PortalConfig
from disc_portal.disc_detector import (
    classify_disc_structure,
    clean_volume_label,
    parse_linux_lsblk_drives,
    parse_nintendo_disc_header,
    parse_tv_volume_label,
)
from disc_portal.inventory import (
    InventoryItem,
    add_or_update_item,
    export_inventory_csv,
    inventory_summary,
    sync_inventory_from_nas,
)
from disc_portal.rippers import (
    apply_makemkv_selection,
    build_makemkv_english_profile,
    parse_makemkv_info_tracks,
    parse_redumper_info,
)
from disc_portal.nas_organizer import (
    format_game_path,
    format_jellyfin_movie_path,
    format_jellyfin_tv_episode_path,
    format_music_dir,
    sanitize_filename,
    transfer_to_nas,
)
from disc_portal.validator import (
    ValidationReport,
    compute_file_hashes,
    match_redump_dat,
    parse_redumper_log,
    save_validation_report,
    scan_raw_device_sectors,
)


def test_classify_disc_structures() -> None:
    assert classify_disc_structure({"BDMV", "CERTIFICATE"}, size_bytes=60 * 1024**3)[0] == "uhd_bluray"
    assert classify_disc_structure({"BDMV", "CERTIFICATE"}, size_bytes=35 * 1024**3)[0] == "bluray"
    assert classify_disc_structure({"VIDEO_TS", "AUDIO_TS"})[0] == "dvd_video"
    assert classify_disc_structure({"Track01.cda", "Track02.cda"})[0] == "audio_cd"
    assert classify_disc_structure({"PS3_GAME", "PS3_DISC.SFB"})[0] == "game_ps3"
    assert classify_disc_structure({"SYSTEM.CNF"}, size_bytes=500 * 1024**2, system_cnf_text="BOOT = cdrom:\\SLUS_001.01")[0] == "game_ps1"
    assert classify_disc_structure({"SYSTEM.CNF"}, size_bytes=2 * 1024**3, system_cnf_text="BOOT2 = cdrom0:\\SLUS_200.01")[0] == "game_ps2"
    assert classify_disc_structure({"default.xbe"})[0] == "game_xbox"
    assert classify_disc_structure({"default.xex"})[0] == "game_xbox360"


def test_nas_path_formatting_and_transfer(tmp_path: Path) -> None:
    cfg = PortalConfig(nas_base_path=str(tmp_path / "NAS"))
    movie = format_jellyfin_movie_path(cfg, "Spider-Man: Into the Spider-Verse", year=2018)
    assert movie.parts[-2:] == ("Spider-Man Into the Spider-Verse (2018)", "Spider-Man Into the Spider-Verse (2018).mkv")

    tv_ep = format_jellyfin_tv_episode_path(cfg, "Cowboy Bebop", season=1, episode=5)
    assert tv_ep.parts[-3:] == ("Cowboy Bebop", "Season 01", "Cowboy Bebop - S01E05.mkv")

    game = format_game_path(cfg, "Shadow of the Colossus", "PlayStation 2", ".iso")
    assert game.parts[-3:] == ("PlayStation 2", "Shadow of the Colossus", "Shadow of the Colossus.iso")

    music = format_music_dir(cfg, "Daft Punk", "Discovery", year=2001)
    assert music.parts[-2:] == ("Daft Punk", "Discovery (2001)")

    assert sanitize_filename('Bad<>:"/\\|?*Name') == "BadName"

    src = tmp_path / "sample.mkv"
    src.write_bytes(b"hello-mkv-data")
    transferred = transfer_to_nas(src, movie)
    assert transferred.exists()
    assert transferred.read_bytes() == b"hello-mkv-data"


def test_sector_scan_hashes_dat_and_certificate(tmp_path: Path) -> None:
    img = tmp_path / "disc.iso"
    img.write_bytes(b"\x01" * (2048 * 10))

    scan = scan_raw_device_sectors(str(img), total_bytes_hint=img.stat().st_size)
    assert scan["total_sectors"] == 10
    assert scan["sectors_verified"] == 10
    assert scan["bad_sectors"] == []

    hashes = compute_file_hashes(img)
    assert hashes["sha256"] == scan["sha256"]
    assert hashes["crc32"] == scan["crc32"]

    dats_dir = tmp_path / "dats"
    dats_dir.mkdir()
    (dats_dir / "Sony - PlayStation 2.dat").write_text(
        f'<datafile><game name="Test Game (USA)"><rom name="disc.iso" sha1="{hashes["sha1"]}" /></game></datafile>',
        encoding="utf-8",
    )
    assert match_redump_dat(dats_dir, sha1=hashes["sha1"]) == "Test Game (USA) (Sony - PlayStation 2)"

    c2, rd = parse_redumper_log("C2 errors: 0\nSCSI errors: 0\n")
    assert (c2, rd) == (0, 0)

    report = ValidationReport(
        report_id="20261203-test-disc",
        created_at="2026-12-03T20:00:00Z",
        drive_model="ASUS BW-16D1HT",
        drive_letter="D:",
        disc_title="Test Game",
        disc_type="game_ps2",
        method="raw_sector_scan",
        total_sectors=10,
        sectors_verified=10,
        crc32=hashes["crc32"],
        md5=hashes["md5"],
        sha1=hashes["sha1"],
        sha256=hashes["sha256"],
        redump_match="Test Game (USA)",
        passed=True,
    )
    json_p, html_p = save_validation_report(report, tmp_path / "reports")
    assert json_p.exists() and html_p.exists()
    assert "PASSED" in html_p.read_text(encoding="utf-8")


def test_fastapi_endpoints() -> None:
    client = TestClient(app)
    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"

    r_cfg = client.get("/api/config")
    assert r_cfg.status_code == 200
    assert "config" in r_cfg.json()

    r_bad = client.post("/api/jobs", json={"job_type": "invalid", "title": "X", "drive_letter": "D:"})
    assert r_bad.status_code == 400


def test_auto_detection_parsers() -> None:
    log = """*** INFO (time check: 0s)
WII [GameParty2.iso]:
    version: 0
    serial: RV2E5D
    title: Game Party 2
*** END (time check: 0s)"""
    parsed = parse_redumper_info(log)
    assert parsed == {"platform": "Wii", "serial": "RV2E5D", "title": "Game Party 2"}

    # Construct a synthetic Wii header (96 bytes)
    hdr = bytearray(96)
    hdr[0:6] = b"RV2E5D"
    hdr[0x18:0x1C] = b"\x5d\x1c\x9e\xa3"
    hdr[0x20:0x2C] = b"Game Party 2"
    wii = parse_nintendo_disc_header(bytes(hdr))
    assert wii == ("game_wii", "Wii", "RV2E5D", "Game Party 2")

    assert clean_volume_label("THE_MATRIX_UHD") == "The Matrix Uhd"
    assert parse_tv_volume_label("SLIDERS_S4D1") == ("Sliders", 4, 1)
    assert parse_tv_volume_label("COWBOY_BEBOP_SEASON_1_DISC_2") == ("Cowboy Bebop", 1, 2)

    lsblk_sample = '{"blockdevices":[{"name":"sr0","type":"rom","model":"ASUS BW-16D1HT","size":4699979776,"label":"GAMEPARTY2","mountpoint":null}]}'
    parsed_linux = parse_linux_lsblk_drives(lsblk_sample)
    assert len(parsed_linux) == 1
    assert parsed_linux[0]["Drive"] == "/dev/sr0"
    assert parsed_linux[0]["MediaLoaded"] is True


def test_makemkv_english_profile(tmp_path: Path) -> None:
    prof = build_makemkv_english_profile(tmp_path / "eng.mmcp.xml")
    xml = prof.read_text(encoding="utf-8")
    assert "app_DefaultSelectionString" in xml
    assert "&amp;(eng|nolang)" in xml


def test_inventory_tracking_and_nas_scan(tmp_path: Path) -> None:
    inv_file = tmp_path / "inventory.json"
    nas = tmp_path / "NAS"
    (nas / "Movies" / "The Matrix (1999)").mkdir(parents=True)
    (nas / "Movies" / "The Matrix (1999)" / "The Matrix (1999).mkv").write_bytes(b"mkv-bytes")
    (nas / "Games" / "Wii" / "Game Party 2").mkdir(parents=True)
    (nas / "Games" / "Wii" / "Game Party 2" / "Game Party 2.iso").write_bytes(b"iso-bytes")

    cfg = PortalConfig(nas_base_path=str(nas))
    items = sync_inventory_from_nas(cfg, path=inv_file)
    assert len(items) == 2

    add_or_update_item(
        InventoryItem(
            item_id="abc",
            title="Discovery",
            category="music",
            ripped_at="2026-12-05T00:00:00Z",
            destination=str(nas / "Music" / "Daft Punk" / "Discovery"),
            file_format="MP3",
            artist="Daft Punk",
            album="Discovery",
            size_bytes=1234,
        ),
        path=inv_file,
    )
    summary = inventory_summary(sync_inventory_from_nas(cfg, path=inv_file))
    assert summary["total"] == 3
    assert summary["movies"] == 1
    assert summary["games"] == 1
    assert summary["music"] == 1
    assert "The Matrix (1999)" in export_inventory_csv(sync_inventory_from_nas(cfg, path=inv_file))


def test_makemkv_track_parsing_and_settings(tmp_path: Path) -> None:
    sample_info = """TINFO:0,9,0,"1:47:12"
SINFO:0,0,1,6201,"Video"
SINFO:0,1,1,6202,"Audio"
SINFO:0,1,3,0,"eng"
SINFO:0,2,1,6202,"Audio"
SINFO:0,2,3,0,"jpn"
SINFO:0,3,1,6203,"Subtitles"
SINFO:0,3,3,0,"eng"
SINFO:0,4,1,6203,"Subtitles"
SINFO:0,4,3,0,"spa"
"""
    tracks = parse_makemkv_info_tracks(sample_info)
    assert len(tracks) == 1
    assert tracks[0]["duration"] == "1:47:12"
    assert tracks[0]["audio"] == ["eng", "jpn"]
    assert tracks[0]["subtitles"] == ["eng", "spa"]

    sconf = tmp_path / "settings.conf"
    sconf.write_text('app_Key = "TESTKEY"\n', encoding="utf-8")
    apply_makemkv_selection("-sel:all,+sel:audio&(eng|jpn)", settings_path=sconf)
    text = sconf.read_text(encoding="utf-8")
    assert 'app_Key = "TESTKEY"' in text
    assert 'app_DefaultSelectionString = "-sel:all,+sel:audio&(eng|jpn)"' in text
