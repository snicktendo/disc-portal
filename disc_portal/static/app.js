const $ = (id) => document.getElementById(id);

let lastDrives = [];

function setupTabs() {
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".nav-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
      btn.classList.add("active");
      $(`tab-${btn.dataset.tab}`).classList.add("active");
      if (btn.dataset.tab === "reports") loadReports();
      if (btn.dataset.tab === "settings") loadSettings();
    });
  });
}

function updateFormVisibility() {
  const mode = $("fType").value;
  $("wrapYear").classList.toggle("hidden", mode === "game" || mode === "validate");
  $("wrapPlatform").classList.toggle("hidden", mode !== "game");
  $("wrapArtist").classList.toggle("hidden", mode !== "music");
  $("wrapAlbum").classList.toggle("hidden", mode !== "music");
}

async function loadHealth() {
  const res = await fetch("/api/health");
  const data = await res.json();
  const setPill = (id, ok, yesText = "Ready", noText = "Missing") => {
    const el = $(id);
    el.textContent = ok ? yesText : noText;
    el.className = `pill ${ok ? "ok" : "err"}`;
  };
  setPill("st-makemkv", data.tools.makemkv);
  setPill("st-redumper", data.tools.redumper);
  setPill("st-ffmpeg", data.tools.ffmpeg);
  setPill("st-nas", data.nas_accessible, "Mounted", "Offline");
}

async function loadDrives() {
  const container = $("driveCards");
  container.innerHTML = `<div class="drive-card">Scanning optical drives...</div>`;
  const res = await fetch("/api/drives");
  const data = await res.json();
  lastDrives = data.drives || [];

  if (!lastDrives.length) {
    container.innerHTML = `<div class="drive-card">No optical drives detected on this Windows host.</div>`;
    return;
  }

  container.innerHTML = lastDrives
    .map((d) => {
      const badge = d.media_loaded
        ? `<span class="pill ok">${d.disc_type}</span>`
        : `<span class="pill muted">No Disc</span>`;
      const gb = d.size_bytes ? `${(d.size_bytes / (1024 ** 3)).toFixed(2)} GB` : "—";
      return `
        <div class="drive-card">
          <div class="drive-head">
            <span class="drive-name">${d.drive_name} (${d.drive_letter})</span>
            ${badge}
          </div>
          <div class="drive-meta">
            <div><strong>Volume:</strong> ${d.volume_label || "—"} &bull; <strong>Size:</strong> ${gb}</div>
            <div><strong>Target Format:</strong> ${d.recommended_format || "—"}</div>
            <div>${d.notes || ""}</div>
          </div>
        </div>
      `;
    })
    .join("");

  const active = lastDrives.find((d) => d.media_loaded) || lastDrives[0];
  if (active) {
    $("fDrive").value = active.drive_letter || "E:";
    if (!$("fTitle").value) {
      if (active.detected_title) {
        $("fTitle").value = active.detected_title;
      } else if (active.volume_label) {
        $("fTitle").value = active.volume_label.replace(/_/g, " ");
      }
    }
    if (active.detected_platform) {
      $("fPlatform").value = active.detected_platform;
    }
    if (active.category === "movie") $("fType").value = "movie";
    else if (active.category === "game") $("fType").value = "game";
    else if (active.category === "music") $("fType").value = "music";
    updateFormVisibility();
  }
}

async function submitJob(jobTypeOverride = null) {
  const driveLetter = $("fDrive").value.trim();
  const driveObj = lastDrives.find((d) => d.drive_letter.toUpperCase() === driveLetter.toUpperCase()) || {};
  const jobType = jobTypeOverride || $("fType").value;
  const title = $("fTitle").value.trim() || driveObj.detected_title || driveObj.volume_label || "Auto";

  const payload = {
    job_type: jobType,
    title,
    drive_letter: driveLetter,
    year: $("fYear").value ? parseInt($("fYear").value, 10) : null,
    platform: $("fPlatform").value,
    artist: $("fArtist").value.trim() || "Unknown Artist",
    album: $("fAlbum").value.trim() || title,
    drive_model: driveObj.drive_name || "ASUS BW-16D1HT",
    disc_type: driveObj.disc_type || "unknown",
    size_bytes: driveObj.size_bytes || 0,
  };

  const res = await fetch("/api/jobs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json();
    alert(`Failed to start job: ${err.detail || res.statusText}`);
    return;
  }
  await loadJobs();
}

async function loadJobs() {
  const res = await fetch("/api/jobs");
  const data = await res.json();
  const jobs = data.jobs || [];
  const el = $("jobsList");
  if (!jobs.length) {
    el.innerHTML = `<div style="color:var(--muted);font-size:13px;">No jobs yet. Insert a disc and start a rip or sector validation.</div>`;
    return;
  }

  el.innerHTML = jobs
    .map((j) => {
      const pillClass = j.status === "completed" ? "ok" : j.status === "failed" ? "err" : "muted";
      const logs = (j.logs || []).slice(-12).join("\n");
      const certLink = j.report_id
        ? `<a href="/api/reports/${j.report_id}/html" target="_blank" style="color:var(--primary);margin-left:10px;">View Certificate</a>`
        : "";
      return `
        <div class="job-item">
          <div class="job-top">
            <strong>${j.title} <span style="color:var(--muted);font-weight:400;">(${j.job_type} &bull; ${j.drive_letter})</span></strong>
            <span><span class="pill ${pillClass}">${j.status} (${j.progress}%)</span>${certLink}</span>
          </div>
          <div class="progress-bar"><div class="progress-fill" style="width:${j.progress}%"></div></div>
          ${j.destination ? `<div style="font-size:12px;color:var(--muted);margin-bottom:6px;">Destination: ${j.destination}</div>` : ""}
          ${j.error ? `<div style="font-size:12px;color:var(--err);margin-bottom:6px;">Error: ${j.error}</div>` : ""}
          ${logs ? `<div class="log-box">${logs}</div>` : ""}
        </div>
      `;
    })
    .join("");
}

async function loadReports() {
  const res = await fetch("/api/reports");
  const data = await res.json();
  const reports = data.reports || [];
  const el = $("reportsList");
  if (!reports.length) {
    el.innerHTML = `<div class="card">No sector validation certificates generated yet.</div>`;
    return;
  }
  el.innerHTML = reports
    .map(
      (r) => `
      <div class="report-item">
        <div class="job-top">
          <strong>${r.disc_title} <span style="color:var(--muted);font-weight:400;">(${r.disc_type})</span></strong>
          <span class="pill ${r.passed ? "ok" : "err"}">${r.passed ? "PASSED (0 Bad Sectors)" : "FAILED"}</span>
        </div>
        <div style="font-size:13px;color:var(--muted);margin-bottom:8px;">
          Drive: ${r.drive_model} &bull; Sectors: ${r.sectors_verified.toLocaleString()} / ${r.total_sectors.toLocaleString()} &bull; SHA-256: <code>${r.sha256.slice(0, 16)}...</code>
        </div>
        <a class="btn secondary" href="/api/reports/${r.report_id}/html" target="_blank">Open Printable Certificate</a>
        <a class="btn secondary" href="/api/reports/${r.report_id}/json" target="_blank">Download JSON</a>
      </div>
    `
    )
    .join("");
}

async function loadSettings() {
  const res = await fetch("/api/config");
  const { config } = await res.json();
  $("sDrive").value = config.drive_letter || "";
  $("sNasBase").value = config.nas_base_path || "";
  $("sMovies").value = config.movies_subdir || "";
  $("sGames").value = config.games_subdir || "";
  $("sMusic").value = config.music_subdir || "";
  $("sMp3").value = config.mp3_quality || "320k";
  $("sMakeMkv").value = config.makemkv_path || "";
  $("sRedumper").value = config.redumper_path || "";
  $("sFfmpeg").value = config.ffmpeg_path || "";
  $("sMinLen").value = config.makemkv_min_length_sec || 1200;
  $("sEnglishOnly").value = config.english_only === false ? "false" : "true";
}

$("settingsForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const payload = {
    drive_letter: $("sDrive").value.trim(),
    nas_base_path: $("sNasBase").value.trim(),
    movies_subdir: $("sMovies").value.trim(),
    games_subdir: $("sGames").value.trim(),
    music_subdir: $("sMusic").value.trim(),
    mp3_quality: $("sMp3").value,
    makemkv_path: $("sMakeMkv").value.trim(),
    redumper_path: $("sRedumper").value.trim(),
    ffmpeg_path: $("sFfmpeg").value.trim(),
    makemkv_min_length_sec: parseInt($("sMinLen").value, 10) || 1200,
    english_only: $("sEnglishOnly").value === "true",
  };
  await fetch("/api/config", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  await loadHealth();
  alert("Settings saved.");
});

$("fType").addEventListener("change", updateFormVisibility);
$("btnRefreshDrives").addEventListener("click", loadDrives);
$("btnRefreshReports").addEventListener("click", loadReports);
$("btnQuickValidate").addEventListener("click", () => submitJob("validate"));
$("ripForm").addEventListener("submit", (e) => {
  e.preventDefault();
  submitJob();
});

setupTabs();
updateFormVisibility();
loadHealth();
loadDrives();
loadJobs();
setInterval(loadJobs, 3000);
setInterval(loadHealth, 10000);
