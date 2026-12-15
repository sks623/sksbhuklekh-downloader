const routeMap = {
  "/": ["Dashboard", "Current selection and run progress.", "dashboardView"],
  "/villages": ["Villages", "Search Odia villages with English aliases.", "villagesView"],
  "/jobs": ["Jobs", "Current run chunks by default.", "jobsView"],
  "/logs": ["Logs", "Latest worker and portal events.", "logsView"],
  "/settings": ["Settings", "Run configuration for the next scrape.", "settingsView"],
};

let tahasils = [];
let selectedVillageIds = new Set();
let uploadedCheckedIds = new Set();
let uploadedVillageIds = [];
let uploadedResolvedRows = [];
let currentRunData = { run: null, metrics: {}, villages: [], jobs: [] };
let selectionStatusData = { metrics: {}, villages: [] };
let checkedSelectionRetryIds = new Set();
let checkedRunRetryIds = new Set();
let selectionRefreshTimer = null;

function currentRoute() {
  return routeMap[location.pathname] ? location.pathname : "/";
}

function setRoute() {
  const [title, subtitle, viewId] = routeMap[currentRoute()];
  document.querySelectorAll(".view").forEach((el) => el.classList.add("hidden"));
  document.getElementById(viewId).classList.remove("hidden");
  document.getElementById("pageTitle").textContent = title;
  document.getElementById("pageSubtitle").textContent = subtitle;
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.route === currentRoute()));
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!response.ok) throw new Error(await response.text());
  return response.json();
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function statusClass(status = "") {
  if (["complete", "done", "success", "scraped"].includes(status)) return "success";
  if (["failed", "error", "stopped"].includes(status)) return "failed";
  if (["waiting", "cooling_down", "paused", "frozen"].includes(status)) return "waiting";
  if (["running", "starting"].includes(status)) return "running";
  if (["queued", "retry", "pending", "not_scraped"].includes(status)) return "queued";
  return "idle";
}

function combinedSelectedIds() {
  return Array.from(new Set([...selectedVillageIds, ...uploadedCheckedIds]))
    .map((id) => Number(id))
    .filter(Boolean);
}

async function refreshSummary() {
  const data = await api("/api/summary");
  tahasils = data.tahasils;
  const workerInput = document.getElementById("workersInput");
  if (workerInput && !workerInput.dataset.initialized) {
    workerInput.value = data.recommended_workers || 5;
    workerInput.dataset.initialized = "yes";
  }
  currentRunData = data.current_run || { run: null, metrics: {}, villages: [], jobs: [] };
  const m = currentRunData.metrics || {};
  document.getElementById("mAssignedVillages").textContent = m.assigned_villages || 0;
  document.getElementById("mRunningVillages").textContent = m.running_villages || 0;
  document.getElementById("mCompletedVillages").textContent = m.completed_villages || 0;
  document.getElementById("mFailedVillages").textContent = m.failed_villages || 0;
  document.getElementById("mLeftVillages").textContent = m.left_villages || 0;
  document.getElementById("mTotalKhatas").textContent = m.total_khatiyans || 0;
  document.getElementById("mScrapedKhatas").textContent = m.scraped_khatiyans || 0;
  document.getElementById("mFailedKhatas").textContent = m.failed_khatiyans || 0;
  document.getElementById("mPendingKhatas").textContent = m.pending_khatiyans || 0;

  const run = currentRunData.run;
  document.getElementById("currentRunLabel").textContent = run
    ? `Run #${run.id} - round ${run.retry_round || 1} - ${run.run_type} - ${run.status}`
    : "No active selection/run";
  document.getElementById("runState").textContent = data.running ? "Running" : "Idle";
  document.getElementById("runState").className = `pill ${data.running ? "running" : "idle"}`;
  renderVillageProgress(currentRunData.villages || []);
  renderWorkers(data.workers);
  populateTahasilFilters();
}

function renderVillageProgress(villages) {
  const body = document.getElementById("runVillagesTable");
  if (!body) return;
  if (!villages.length) {
    body.innerHTML = `<tr><td colspan="12">No villages assigned in the current run.</td></tr>`;
    return;
  }
  body.innerHTML = villages.map((v) => {
    const canRetry = Boolean(v.can_retry_failed);
    const checked = checkedRunRetryIds.has(Number(v.id)) ? "checked" : "";
    const retryButton = canRetry
      ? `<button class="retry-village-failed" data-village-id="${v.id}">Retry failed</button>`
      : "";
    const worker = v.worker_id ? `${escapeHtml(v.worker_id)}<br><small>${escapeHtml(v.current_khatiyan || "")}</small>` : "-";
    return `
      <tr class="status-row-${statusClass(v.status)}">
        <td><input type="checkbox" class="run-retry-check" data-village-id="${v.id}" ${checked} ${canRetry ? "" : "disabled"}></td>
        <td>${escapeHtml(v.tahasil_alias || v.tahasil_name)}<br><small>${escapeHtml(v.tahasil_name || "")}</small></td>
        <td>${escapeHtml(v.name)}</td>
        <td>${escapeHtml(v.name_alias || "")}</td>
        <td>${worker}</td>
        <td><span class="pill ${statusClass(v.status)}">${escapeHtml(v.status)}</span></td>
        <td>${v.total_khatiyans || 0}</td>
        <td>${v.scraped_khatiyans || 0}</td>
        <td>${v.failed_khatiyans || 0}</td>
        <td>${v.pending_khatiyans || 0}</td>
        <td>${v.completion_percent || 0}%</td>
        <td>${retryButton}</td>
      </tr>
    `;
  }).join("");
}

function renderWorkers(workers) {
  const box = document.getElementById("workers");
  box.innerHTML = workers.length ? "" : `<p>No workers active.</p>`;
  for (const w of workers) {
    const card = document.createElement("article");
    card.className = "worker-card";
    card.innerHTML = `
      <span>${escapeHtml(w.worker_id)}</span>
      <strong>${escapeHtml(w.message || "Idle")}</strong>
      <span class="pill ${statusClass(w.status)}">${escapeHtml(w.status)}</span>
      <p>Job ${w.current_job_id || "-"} - Village ${w.current_village_id || "-"} - Khatiyan ${w.current_khatiyan || "-"}</p>
      <p>Success ${w.success_count || 0} - Failed ${w.failed_count || 0}</p>
    `;
    box.appendChild(card);
  }
}

function populateTahasilFilters() {
  for (const id of ["tahasilFilter", "startTahasil"]) {
    const select = document.getElementById(id);
    if (!select || select.dataset.loaded === "yes") continue;
    select.innerHTML = `<option value="">All tahasils</option>` + tahasils
      .map((t) => `<option value="${t.id}">${escapeHtml(t.name_alias || t.name)} - ${escapeHtml(t.name)}</option>`)
      .join("");
    select.dataset.loaded = "yes";
  }
}

async function refreshSelectionStatus() {
  const ids = combinedSelectedIds();
  const body = document.getElementById("selectionStatusTable");
  const label = document.getElementById("selectionStatusLabel");
  if (!body || !label) return;
  if (!ids.length) {
    selectionStatusData = { metrics: {}, villages: [] };
    label.textContent = "No active selection";
    body.innerHTML = `<tr><td colspan="12">Select or upload villages to see local downloaded, failed, and missing khata status.</td></tr>`;
    return;
  }
  selectionStatusData = await api("/api/selection/status", {
    method: "POST",
    body: JSON.stringify({ village_ids: ids }),
  });
  const m = selectionStatusData.metrics || {};
  label.textContent = `${m.assigned_villages || 0} selected - ${m.scraped_khatiyans || 0}/${m.total_khatiyans || 0} khatas scraped - ${m.failed_khatiyans || 0} failed`;
  renderSelectionStatus(selectionStatusData.villages || []);
}

function renderSelectionStatus(villages) {
  const body = document.getElementById("selectionStatusTable");
  if (!villages.length) {
    body.innerHTML = `<tr><td colspan="12">No selected villages found.</td></tr>`;
    return;
  }
  body.innerHTML = villages.map((v) => {
    const canRetry = Boolean(v.can_retry_failed);
    const canDownload = Boolean(v.can_download_missing);
    const checked = checkedSelectionRetryIds.has(Number(v.id)) ? "checked" : "";
    const khataRows = (v.khatiyans || []).map((k) => `
      <span class="khata-chip ${statusClass(k.status)}">
        ${escapeHtml(k.option_text ?? k.khatiyan_number)}: ${escapeHtml(k.status)}
        ${k.stored_plot_rows ? ` (${k.stored_plot_rows} rows)` : ""}
      </span>
    `).join("");
    return `
      <tr class="status-row-${statusClass(v.status)}">
        <td><input type="checkbox" class="selection-retry-check" data-village-id="${v.id}" ${checked} ${canRetry ? "" : "disabled"}></td>
        <td>${escapeHtml(v.tahasil_alias || v.tahasil_name)}<br><small>${escapeHtml(v.tahasil_name || "")}</small></td>
        <td>
          ${escapeHtml(v.name)}
          <details>
            <summary>Khata detail</summary>
            <div class="khata-list">${khataRows || "No khatas known yet. Worker will load the dropdown first."}</div>
          </details>
        </td>
        <td>${escapeHtml(v.name_alias || "")}</td>
        <td><span class="pill ${statusClass(v.status)}">${escapeHtml(v.status)}</span></td>
        <td>${v.total_khatiyans || 0}</td>
        <td>${v.scraped_khatiyans || 0}</td>
        <td>${v.failed_khatiyans || 0}</td>
        <td>${v.pending_khatiyans || 0}</td>
        <td>${v.completion_percent || 0}%</td>
        <td>${escapeHtml(v.last_updated || "-")}</td>
        <td class="row-actions">
          <button class="download-village-missing" data-village-id="${v.id}" ${canDownload ? "" : "disabled"}>Download missing</button>
          <button class="retry-village-failed" data-village-id="${v.id}" ${canRetry ? "" : "disabled"}>Retry failed</button>
          <button class="download-village-all-open" data-village-id="${v.id}">Missing + failed</button>
        </td>
      </tr>
    `;
  }).join("");
}

async function refreshVillages() {
  const search = document.getElementById("villageSearch").value;
  const status = document.getElementById("statusFilter").value;
  const tahasil = document.getElementById("tahasilFilter").value;
  const query = new URLSearchParams({ search, status, limit: "300" });
  if (tahasil) query.set("tahasil_id", tahasil);
  const data = await api(`/api/villages?${query}`);
  const body = document.getElementById("villagesTable");
  body.innerHTML = "";
  for (const v of data.villages) {
    const complete = v.is_completed ? "Complete" : v.failed_khatiyans > 0 ? "Failed" : "Pending";
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><input type="checkbox" class="village-check" data-village-id="${v.id}" ${selectedVillageIds.has(v.id) ? "checked" : ""}></td>
      <td>${escapeHtml(v.tahasil_alias || v.tahasil_name)}<br><small>${escapeHtml(v.tahasil_name)}</small></td>
      <td>${escapeHtml(v.name)}</td>
      <td>${escapeHtml(v.name_alias || "")}</td>
      <td>${v.scraped_khatiyans || 0}/${v.total_khatiyans || 0}<br><small>${v.failed_khatiyans || 0} failed</small></td>
      <td><span class="pill ${statusClass(complete.toLowerCase())}">${complete}</span></td>
      <td><input class="alias-input" data-village-id="${v.id}" value="${escapeHtml(v.manual_alias || v.name_alias || "")}" aria-label="Alias for ${escapeHtml(v.name)}"></td>
    `;
    body.appendChild(tr);
  }
  updateSelectedCount();
}

async function refreshJobs() {
  const includeHistory = document.getElementById("showJobHistory")?.checked || false;
  const data = await api(`/api/jobs?include_history=${includeHistory ? "true" : "false"}`);
  const summary = document.getElementById("jobsSummary");
  const metrics = data.metrics || {};
  summary.innerHTML = data.run
    ? `<strong>Run #${data.run.id} - round ${data.run.retry_round || 1}</strong><span>${escapeHtml(data.run.run_type)} - ${escapeHtml(data.run.status)} - ${metrics.completed_villages || 0}/${metrics.assigned_villages || 0} villages complete - ${metrics.left_villages || 0} left</span>`
    : `<strong>${includeHistory ? "History" : "No current run"}</strong>`;
  const list = document.getElementById("jobsList");
  list.innerHTML = "";
  for (const job of data.jobs) {
    const div = document.createElement("div");
    div.className = "job";
    const villages = JSON.parse(job.village_ids || "[]");
    div.innerHTML = `
      <strong>#${job.id}</strong>
      <span>${job.job_kind === "discovery" ? "Discover village khatas" : `${job.khata_count || 0} khatas`} - batch ${job.chunk_index}</span>
      <span class="pill ${statusClass(job.status)}">${escapeHtml(job.status)}</span>
      <span>${escapeHtml(job.worker_id || "-")}</span>
    `;
    list.appendChild(div);
  }
}

async function refreshLogs() {
  const data = await api("/api/logs");
  const logsBox = document.getElementById("logsBox");
  logsBox.textContent = data.logs
    .map((l) => `[${l.created_at}] [${l.level}] ${l.worker_id || "-"} ${l.message}`)
    .join("\n");
  logsBox.scrollTop = 0;
}

function buildRunPayload(extra = {}) {
  const combinedVillageIds = combinedSelectedIds();
  const force = document.getElementById("forceInput").checked;
  return {
    workers: Number(document.getElementById("workersInput").value || 5),
    engine: "browser",
    khata_batch_size: Number(document.getElementById("chunkInput").value || 100),
    headless: document.getElementById("headlessInput").checked,
    output_mode: document.getElementById("outputMode").value,
    tahasil_id: document.getElementById("startTahasil").value ? Number(document.getElementById("startTahasil").value) : null,
    village_ids: combinedVillageIds.length ? combinedVillageIds : null,
    force,
    run_mode: force ? "force" : "missing_and_failed",
    cooldown_after_success: Number(document.getElementById("cooldownAfterSuccess").value ?? 0),
    failure_cooldown_threshold: Number(document.getElementById("failureCooldownThreshold").value || 5),
    cooldown_seconds: Number(document.getElementById("cooldownSeconds").value ?? 180),
    max_job_attempts: Number(document.getElementById("maxJobAttempts").value || 1),
    ...extra,
  };
}

async function startRun() {
  const result = await api("/api/run/start", { method: "POST", body: JSON.stringify(buildRunPayload()) });
  if (!result.started) alert(result.message || "Run did not start.");
  await refreshAll();
}

async function startVillageIds(villageIds, runMode = "missing_and_failed") {
  const uniqueIds = Array.from(new Set(villageIds.map((id) => Number(id)).filter(Boolean)));
  if (!uniqueIds.length) {
    alert("Select at least one matched village first.");
    return;
  }
  const result = await api("/api/run/start", {
    method: "POST",
    body: JSON.stringify(buildRunPayload({ tahasil_id: null, village_ids: uniqueIds, run_mode: runMode, force: runMode === "force" })),
  });
  if (!result.started) alert(result.message || "No missing khatas found for selected villages.");
  await refreshAll();
}

async function retryFailedVillages(villageIds) {
  const uniqueIds = Array.from(new Set(villageIds.map((id) => Number(id)).filter(Boolean)));
  if (!uniqueIds.length) {
    alert("Tick at least one village with failed khatas first.");
    return;
  }
  const result = await api("/api/run/retry-failed", {
    method: "POST",
    body: JSON.stringify(buildRunPayload({ tahasil_id: null, village_ids: uniqueIds, run_mode: "failed_only", force: false })),
  });
  if (!result.started) alert(result.message || "No failed khatas found for retry.");
  await refreshAll();
}

async function downloadMissingVillages(villageIds) {
  const uniqueIds = Array.from(new Set(villageIds.map((id) => Number(id)).filter(Boolean)));
  if (!uniqueIds.length) {
    alert("Select at least one village first.");
    return;
  }
  const result = await api("/api/run/download-missing", {
    method: "POST",
    body: JSON.stringify(buildRunPayload({ tahasil_id: null, village_ids: uniqueIds, run_mode: "missing_only", force: false })),
  });
  if (!result.started) alert(result.message || "No missing khatas found for selected villages.");
  await refreshAll();
}

async function exportFinalExcel() {
  const ids = combinedSelectedIds();
  const result = await api("/api/export/final-excel", {
    method: "POST",
    body: JSON.stringify({ village_ids: ids.length ? ids : null }),
  });
  const box = document.getElementById("finalExcelResult");
  box.innerHTML = result.ok
    ? `<strong>Final Excel ready:</strong><span>${escapeHtml(result.path)} - ${result.rows} rows</span>`
    : `<strong>Export failed.</strong>`;
}

function updateSelectedCount() {
  const label = document.getElementById("selectedCount");
  const combinedCount = combinedSelectedIds().length;
  if (label) label.textContent = `${combinedCount} selected`;
  scheduleSelectionStatusRefresh();
}

function scheduleSelectionStatusRefresh() {
  clearTimeout(selectionRefreshTimer);
  selectionRefreshTimer = setTimeout(() => {
    refreshSelectionStatus().catch((error) => console.error(error));
  }, 150);
}

async function saveAlias(input) {
  await api("/api/aliases", {
    method: "POST",
    body: JSON.stringify({ village_id: Number(input.dataset.villageId), manual_alias: input.value }),
  });
  await refreshVillages();
}

async function refreshAll() {
  await refreshSummary();
  await refreshSelectionStatus();
  if (!document.getElementById("villagesView").classList.contains("hidden")) await refreshVillages();
  if (!document.getElementById("jobsView").classList.contains("hidden")) await refreshJobs();
  if (!document.getElementById("logsView").classList.contains("hidden")) await refreshLogs();
}

async function runControl(path) {
  const result = await api(path, { method: "POST" });
  if (result.message) alert(result.message);
  await refreshAll();
}

document.querySelectorAll("nav a").forEach((a) => {
  a.addEventListener("click", (event) => {
    event.preventDefault();
    history.pushState({}, "", a.href);
    setRoute();
    refreshAll();
  });
});
window.addEventListener("popstate", () => { setRoute(); refreshAll(); });

document.getElementById("startBtn").addEventListener("click", startRun);
document.getElementById("pauseBtn").addEventListener("click", () => runControl("/api/run/pause"));
document.getElementById("resumeBtn").addEventListener("click", () => runControl("/api/run/resume"));
document.getElementById("stopBtn").addEventListener("click", () => runControl("/api/run/stop"));
document.getElementById("recoverBtn").addEventListener("click", () => runControl("/api/run/recover"));
document.getElementById("generateFinalExcel").addEventListener("click", exportFinalExcel);

document.getElementById("runVillagesTable").addEventListener("click", (event) => {
  if (event.target.matches(".retry-village-failed")) retryFailedVillages([event.target.dataset.villageId]);
});
document.getElementById("runVillagesTable").addEventListener("change", (event) => {
  if (event.target.matches(".run-retry-check")) {
    const id = Number(event.target.dataset.villageId);
    if (event.target.checked) checkedRunRetryIds.add(id);
    else checkedRunRetryIds.delete(id);
  }
});
document.getElementById("retryRunCheckedFailed").addEventListener("click", () => retryFailedVillages([...checkedRunRetryIds]));
document.getElementById("selectRunFailed").addEventListener("click", () => {
  checkedRunRetryIds = new Set((currentRunData.villages || []).filter((v) => v.can_retry_failed).map((v) => Number(v.id)));
  renderVillageProgress(currentRunData.villages || []);
});

document.getElementById("selectionStatusTable").addEventListener("click", (event) => {
  if (event.target.matches(".retry-village-failed")) retryFailedVillages([event.target.dataset.villageId]);
  if (event.target.matches(".download-village-missing")) downloadMissingVillages([event.target.dataset.villageId]);
  if (event.target.matches(".download-village-all-open")) startVillageIds([event.target.dataset.villageId], "missing_and_failed");
});
document.getElementById("selectionStatusTable").addEventListener("change", (event) => {
  if (event.target.matches(".selection-retry-check")) {
    const id = Number(event.target.dataset.villageId);
    if (event.target.checked) checkedSelectionRetryIds.add(id);
    else checkedSelectionRetryIds.delete(id);
  }
});
document.getElementById("retryCheckedFailed").addEventListener("click", () => retryFailedVillages([...checkedSelectionRetryIds]));
document.getElementById("downloadSelectedMissing").addEventListener("click", () => downloadMissingVillages(combinedSelectedIds()));
document.getElementById("downloadSelectedMissingFailed").addEventListener("click", () => startVillageIds(combinedSelectedIds(), "missing_and_failed"));
document.getElementById("selectFailedStatus").addEventListener("click", () => {
  checkedSelectionRetryIds = new Set((selectionStatusData.villages || []).filter((v) => v.can_retry_failed).map((v) => Number(v.id)));
  renderSelectionStatus(selectionStatusData.villages || []);
});

document.getElementById("showJobHistory").addEventListener("change", refreshJobs);
document.getElementById("villageSearch").addEventListener("input", () => refreshVillages());
document.getElementById("statusFilter").addEventListener("change", () => refreshVillages());
document.getElementById("tahasilFilter").addEventListener("change", () => refreshVillages());
document.getElementById("villagesTable").addEventListener("change", (event) => {
  if (event.target.matches(".alias-input")) saveAlias(event.target);
  if (event.target.matches(".village-check")) {
    const id = Number(event.target.dataset.villageId);
    if (event.target.checked) selectedVillageIds.add(id);
    else selectedVillageIds.delete(id);
    updateSelectedCount();
  }
});
document.getElementById("selectVisible").addEventListener("click", () => {
  document.querySelectorAll(".village-check").forEach((box) => {
    box.checked = true;
    selectedVillageIds.add(Number(box.dataset.villageId));
  });
  updateSelectedCount();
});
document.getElementById("clearSelected").addEventListener("click", () => {
  selectedVillageIds.clear();
  document.querySelectorAll(".village-check").forEach((box) => { box.checked = false; });
  updateSelectedCount();
});
document.getElementById("startSelected").addEventListener("click", () => startVillageIds(combinedSelectedIds()));
document.getElementById("uploadVillages").addEventListener("click", uploadVillages);
document.getElementById("selectUploaded").addEventListener("click", () => {
  uploadedResolvedRows.forEach((item) => {
    if (item.selectedId) uploadedCheckedIds.add(Number(item.selectedId));
  });
  syncUploadedSelection();
  renderUploadPreview();
});
document.getElementById("clearUploaded").addEventListener("click", () => {
  uploadedCheckedIds.clear();
  syncUploadedSelection();
  renderUploadPreview();
});
document.getElementById("startUploaded").addEventListener("click", () => startVillageIds(uploadedVillageIds));
document.getElementById("uploadPreview").addEventListener("change", (event) => {
  if (event.target.matches(".uploaded-check")) {
    const id = Number(event.target.dataset.villageId || 0);
    if (id && event.target.checked) uploadedCheckedIds.add(id);
    if (id && !event.target.checked) uploadedCheckedIds.delete(id);
    syncUploadedSelection();
  }
  if (event.target.matches(".ambiguous-village-select")) {
    const rowIndex = Number(event.target.dataset.rowIndex);
    const chosenId = Number(event.target.value || 0);
    const previousId = Number(uploadedResolvedRows[rowIndex].selectedId || 0);
    if (previousId) uploadedCheckedIds.delete(previousId);
    if (chosenId) {
      uploadedResolvedRows[rowIndex].selectedId = chosenId;
      uploadedCheckedIds.add(chosenId);
    } else {
      delete uploadedResolvedRows[rowIndex].selectedId;
    }
    syncUploadedSelection();
    renderUploadPreview();
  }
});
document.getElementById("rebuildAliases").addEventListener("click", async () => {
  await api("/api/aliases/rebuild", { method: "POST" });
  await refreshVillages();
});

setRoute();
refreshAll();
let refreshing = false;
setInterval(async () => {
  if (refreshing) return;
  refreshing = true;
  try { await refreshAll(); } catch (error) { console.error(error); } finally { refreshing = false; }
}, 3000);

async function uploadVillages() {
  const input = document.getElementById("villageFile");
  const preview = document.getElementById("uploadPreview");
  const startButton = document.getElementById("startUploaded");
  if (!input.files.length) {
    alert("Choose an Excel or CSV file first.");
    return;
  }
  const form = new FormData();
  form.append("file", input.files[0]);
  const response = await fetch("/api/villages/upload", { method: "POST", body: form });
  const data = await response.json();
  if (!data.ok) {
    uploadedResolvedRows = [];
    uploadedCheckedIds.clear();
    syncUploadedSelection();
    preview.classList.remove("hidden");
    preview.innerHTML = `<strong>${escapeHtml(data.error || "Upload failed")}</strong>`;
    startButton.disabled = true;
    return;
  }
  uploadedResolvedRows = data.resolved.map((item) => ({
    ...item,
    selectedId: item.matches && item.matches.length === 1 ? item.matches[0].id : null,
  }));
  uploadedCheckedIds = new Set(uploadedResolvedRows
    .map((item) => Number(item.selectedId || 0))
    .filter(Boolean));
  syncUploadedSelection();
  renderUploadPreview();
}

function syncUploadedSelection() {
  const availableIds = new Set(uploadedResolvedRows
    .map((item) => Number(item.selectedId || 0))
    .filter(Boolean));
  uploadedCheckedIds = new Set([...uploadedCheckedIds].filter((id) => availableIds.has(Number(id))));
  uploadedVillageIds = Array.from(uploadedCheckedIds);
  const hasUploadRows = uploadedResolvedRows.length > 0;
  const hasResolvableRows = availableIds.size > 0;
  document.getElementById("startUploaded").disabled = uploadedVillageIds.length === 0;
  document.getElementById("selectUploaded").disabled = !hasResolvableRows;
  document.getElementById("clearUploaded").disabled = !hasUploadRows || uploadedVillageIds.length === 0;
  updateSelectedCount();
}

function renderUploadPreview() {
  const preview = document.getElementById("uploadPreview");
  const selectedUnique = Array.from(new Set(uploadedVillageIds));
  const ambiguousCount = uploadedResolvedRows.filter((item) => item.status === "ambiguous" && !item.selectedId).length;
  const unmatchedCount = uploadedResolvedRows.filter((item) => item.status === "unmatched").length;
  const rows = uploadedResolvedRows.map((item, index) => {
    const selectedMatch = item.matches?.find((match) => Number(match.id) === Number(item.selectedId));
    const cls = item.status === "matched" ? "" : item.status === "ambiguous" ? "row-warn" : "row-bad";
    const checked = item.selectedId && uploadedCheckedIds.has(Number(item.selectedId)) ? "checked" : "";
    const disabled = item.selectedId ? "" : "disabled";
    let matchControl = "No match";
    if (item.status === "matched" && selectedMatch) {
      matchControl = `${escapeHtml(selectedMatch.tahasil_alias || selectedMatch.tahasil_name)} / ${escapeHtml(selectedMatch.name)} / ${escapeHtml(selectedMatch.name_alias || "")}`;
    } else if (item.status === "ambiguous" && item.matches?.length) {
      const options = item.matches.map((match) => `
        <option value="${match.id}" ${Number(match.id) === Number(item.selectedId) ? "selected" : ""}>
          ${escapeHtml(match.tahasil_alias || match.tahasil_name)} / ${escapeHtml(match.name)} / ${escapeHtml(match.name_alias || "")}
        </option>
      `).join("");
      matchControl = `
        <select class="ambiguous-village-select" data-row-index="${index}">
          <option value="">Choose correct tahasil / village</option>
          ${options}
        </select>
      `;
    }
    const selectedText = item.selectedId
      ? (uploadedCheckedIds.has(Number(item.selectedId)) ? "Selected" : "Ready, not selected")
      : item.status === "ambiguous" ? "Needs tahasil choice" : item.status;
    return `
      <tr class="${cls}">
        <td><input type="checkbox" class="uploaded-check" data-village-id="${item.selectedId || ""}" ${checked} ${disabled}></td>
        <td>${item.row}</td>
        <td>${escapeHtml(item.input)}</td>
        <td>${escapeHtml(selectedText)}</td>
        <td>${matchControl}</td>
      </tr>
    `;
  }).join("");

  preview.classList.remove("hidden");
  preview.innerHTML = `
    <div class="upload-summary">
      <strong>${selectedUnique.length} uploaded villages automatically selected for scraping.</strong>
      <span>${ambiguousCount} ambiguous need tahasil choice. ${unmatchedCount} unmatched.</span>
    </div>
    <table>
      <thead><tr><th>Use</th><th>Row</th><th>Input</th><th>Selection</th><th>Matched village / tahasil</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>
  `;
}
