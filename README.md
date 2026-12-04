# DiscPortal — Optical Media Preservation & NAS Ripping Portal

A local web portal for Windows that automatically detects inserted optical media, rips it in the appropriate format, names it cleanly, and moves it to your NAS — with built-in **sector-level validation** and printable buyer certificates. 
**Created with Google Antigravity**

## Features
* **Movies (4K UHD / Blu-ray / DVD):** Lossless `.mkv` remux via **MakeMKV** (`makemkvcon64.exe`), organized in Jellyfin format (`Movies/Title (Year)/Title (Year).mkv`).
* **Video Games:** Archival `.iso` or `.bin`/`.cue` dumps via **Redumper** (`redumper.exe`), with automatic system & title detection from disc headers/info (`Games/<Platform>/<Title>/`).
* **Music CDs:** High-quality `320 kbps` CBR (or `V0`) MP3 encoding via **FFmpeg** (`Music/<Artist>/<Album (Year)>/`).
* **Sector Validation Certificates:** Verifies every sector (via Redumper C2/SCSI checks or sequential raw LBA scan), computes CRC32/MD5/SHA-1/SHA-256, matches optional local Redump `.dat` files, and generates printable HTML & JSON certificates.

## Quick Start
1. **Install Python dependencies:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\pip install -r requirements.txt
   ```
2. **Download required ripping tools** (MakeMKV, FFmpeg, Redumper — no firmware tools included):
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\setup_tools.ps1
   ```
3. **Launch the portal:**
   Run `start_portal.bat` and open `http://127.0.0.1:8765`.
4. **Configure NAS path:**
   In **NAS & Tools Settings**, set your mapped drive or UNC path (e.g. `Y:\Media` or `\\NAS\Media`).

## Running Tests
```powershell
.\.venv\Scripts\pytest -v
```
