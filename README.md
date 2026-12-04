# DiscPortal — Optical Media Preservation & NAS Ripping Portal

A cross-platform (**Windows** & **Linux / Proxmox**) local web portal that automatically detects inserted optical media, rips it in the appropriate format, names it cleanly, and stores it on your NAS — with built-in **sector-level validation** and printable buyer certificates.

## Features
* **Movies (4K UHD / Blu-ray / DVD):** Lossless `.mkv` remux via **MakeMKV**, organized in Jellyfin format (`Movies/Title (Year)/Title (Year).mkv`).
* **Video Games:** Archival `.iso` or `.bin`/`.cue` dumps via **Redumper**, with automatic system & title detection from disc headers/info (`Games/<Platform>/<Title>/`).
* **Music CDs:** High-quality `320 kbps` CBR (or `V0`) MP3 encoding via **FFmpeg** (`Music/<Artist>/<Album (Year)>/`).
* **Sector Validation Certificates:** Verifies every sector (via Redumper C2/SCSI checks or sequential raw LBA scan), computes CRC32/MD5/SHA-1/SHA-256, matches optional local Redump `.dat` files, and generates printable HTML & JSON certificates.

---

## Windows Version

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

---

## Linux / Proxmox LXC Version

Designed for Debian/Ubuntu (including a privileged Proxmox LXC container with `/dev/sr*` + `/dev/sg*` optical drive passthrough and your NAS/Drobo bind-mounted at `/srv/drobo/media`).

1. **Install ripping tools & system dependencies** (FFmpeg, Redumper, MakeMKV CLI — no firmware tools included):
   ```bash
   chmod +x setup_tools_linux.sh start_portal.sh
   ./setup_tools_linux.sh
   ```
2. **Install Python dependencies:**
   ```bash
   python3 -m venv .venv
   ./.venv/bin/pip install -r requirements.txt
   ```
3. **Launch the portal:**
   ```bash
   ./start_portal.sh
   ```
   Open `http://<HOST_IP>:8765` in your browser and set your NAS path (e.g. `/srv/drobo/media`) and drive (e.g. `/dev/sr0`) in **NAS & Tools Settings**.

---

## Running Tests
```bash
# Windows
.\.venv\Scripts\pytest -v

# Linux
./.venv/bin/pytest -v
```
