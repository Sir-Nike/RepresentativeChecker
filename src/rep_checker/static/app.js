const state = {
  user: null,
  claimFilter: "pending",
  bugFilter: "open",
  claimSearch: "",
  claimGeoFilter: "",
  dirSearch: "",
  repReqFilter: "all",
  reqSearch: "",
  traSearch: "",
  locations: [],
  medicines: [],
  doctors: [],
  representatives: [],
  transactions: [],
  requirements: [],
  users: [],
  claims: [],
  bugReports: [],
  repRequirements: [],
  repClaims: [],
  repReport: null,
};

let confirmResolver = null;
let previewObjectUrl = null;
let geoRequestToken = 0;
let claimsReqToken = 0;
let reportReqToken = 0;
let bugsReqToken = 0;
const openModalStack = [];

const CONNECTION_STATUS = {
  ONLINE: "online",
  OFFLINE: "offline",
  SERVER_DOWN: "server_down",
};

let connectionStatus = CONNECTION_STATUS.ONLINE;
let healthPollTimer = null;
let healthCheckToken = 0;

const CONNECTION_BANNER_CONFIG = {
  [CONNECTION_STATUS.OFFLINE]: {
    className: "is-offline",
    message:
      "No internet connection. You may be viewing cached data — changes cannot be saved until you reconnect.",
  },
  [CONNECTION_STATUS.SERVER_DOWN]: {
    className: "is-server-down",
    message:
      "Server unreachable. The backend appears to be down — you may be viewing a cached page. Changes cannot be saved right now.",
  },
};

function getUnavailableStatus() {
  return navigator.onLine ? CONNECTION_STATUS.SERVER_DOWN : CONNECTION_STATUS.OFFLINE;
}

function syncBannerHeightVar() {
  const banner = document.getElementById("connection-banner");
  const height = banner && !banner.classList.contains("hidden") ? banner.offsetHeight : 0;
  document.documentElement.style.setProperty("--banner-h", `${height}px`);
}

function setConnectionStatus(nextStatus) {
  const prevStatus = connectionStatus;
  connectionStatus = nextStatus;

  const banner = document.getElementById("connection-banner");
  const textEl = document.getElementById("connection-banner-text");
  if (!banner || !textEl) return;

  banner.classList.remove("is-offline", "is-server-down");
  const cfg = CONNECTION_BANNER_CONFIG[nextStatus];
  if (cfg) {
    banner.classList.add(cfg.className);
    banner.classList.remove("hidden");
    textEl.textContent = cfg.message;
    syncBannerHeightVar();
  } else {
    banner.classList.add("hidden");
    textEl.textContent = "";
    syncBannerHeightVar();
    if (
      prevStatus === CONNECTION_STATUS.OFFLINE ||
      prevStatus === CONNECTION_STATUS.SERVER_DOWN
    ) {
      showToast("Connection restored.", "success");
      if (state.user && state.user.role === "rep") {
        syncOfflineClaims().catch(() => {});
      }
    }
  }
}

window.addEventListener("resize", syncBannerHeightVar);

async function checkServerHealth() {
  const token = ++healthCheckToken;
  if (!navigator.onLine) {
    setConnectionStatus(CONNECTION_STATUS.OFFLINE);
    return false;
  }

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), 5000);
  try {
    const res = await fetch("/api/health", {
      cache: "no-store",
      credentials: "same-origin",
      signal: controller.signal,
    });
    if (token !== healthCheckToken) {
      return connectionStatus === CONNECTION_STATUS.ONLINE;
    }
    if (res.ok) {
      setConnectionStatus(CONNECTION_STATUS.ONLINE);
      return true;
    }
    setConnectionStatus(getUnavailableStatus());
    return false;
  } catch {
    if (token !== healthCheckToken) {
      return connectionStatus === CONNECTION_STATUS.ONLINE;
    }
    setConnectionStatus(getUnavailableStatus());
    return false;
  } finally {
    clearTimeout(timeoutId);
  }
}

function scheduleHealthPoll() {
  if (healthPollTimer) {
    clearTimeout(healthPollTimer);
    healthPollTimer = null;
  }
  const delayMs = connectionStatus === CONNECTION_STATUS.SERVER_DOWN ? 15000 : 30000;
  healthPollTimer = setTimeout(async () => {
    if (document.visibilityState === "visible" && navigator.onLine) {
      await checkServerHealth();
    }
    scheduleHealthPoll();
  }, delayMs);
}

async function withBusy(btn, busyText, fn) {
  if (!btn) return fn();
  const prevText = btn.textContent;
  btn.disabled = true;
  if (busyText) btn.textContent = busyText;
  try {
    return await fn();
  } finally {
    btn.disabled = false;
    btn.textContent = prevText;
  }
}

// --- Utilities ---

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function showToast(message, type = "success") {
  const region = document.getElementById("toast-region");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  region.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, 4000);
}

async function api(path, options = {}) {
  const isFormData = options.body instanceof FormData;
  const headers = isFormData
    ? { ...(options.headers || {}) }
    : { "Content-Type": "application/json", ...(options.headers || {}) };

  let response;
  try {
    response = await fetch(path, {
      credentials: "same-origin",
      headers,
      ...options,
    });
  } catch {
    const nextStatus = getUnavailableStatus();
    setConnectionStatus(nextStatus);
    const err = new Error(
      nextStatus === CONNECTION_STATUS.OFFLINE
        ? "No internet connection."
        : "Cannot reach server. Please check that the server is running."
    );
    err.isNetworkError = true;
    throw err;
  }

  if (response.status >= 502 && response.status <= 504) {
    setConnectionStatus(CONNECTION_STATUS.SERVER_DOWN);
  } else {
    setConnectionStatus(CONNECTION_STATUS.ONLINE);
  }

  if (response.status === 204) return null;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    if (typeof data.detail === "string") {
      message = data.detail;
    } else if (Array.isArray(data.detail) && data.detail.length) {
      message = data.detail.map((d) => d.msg || JSON.stringify(d)).join("; ");
    }
    const err = new Error(message);
    err.status = response.status;
    throw err;
  }
  return data;
}

function statusPill(status) {
  const map = {
    approved: ["pill-ok", "Approved"],
    pending: ["pill-warn", "Pending Review"],
    rejected: ["pill-bad", "Rejected"],
    unclaimed: ["pill-neutral", "Not Submitted"],
  };
  const [cls, label] = map[status] || ["pill-neutral", status];
  return `<span class="pill ${cls}">${escapeHtml(label)}</span>`;
}

function geoPill(claim) {
  if (claim.location_status === "verified") {
    const dist = claim.distance_km != null ? ` (${claim.distance_km.toFixed(2)} km)` : "";
    return `<span class="pill pill-ok" title="Device GPS verified within allowed radius">GPS Verified${dist}</span>`;
  }
  if (claim.location_status === "out_of_range") {
    const dist = claim.distance_km != null ? ` (${claim.distance_km.toFixed(1)} km away)` : "";
    return `<span class="pill pill-bad" title="Device GPS outside allowed radius">GPS Out of Range${dist}</span>`;
  }
  if (claim.latitude != null && claim.longitude != null) {
    return `<span class="pill pill-info" title="GPS captured, no reference coordinates">GPS Logged</span>`;
  }
  return `<span class="pill pill-neutral" title="No device GPS attached">No GPS</span>`;
}

function renderGeoDetails(claim) {
  if (claim.latitude == null || claim.longitude == null) return "";
  const lat = claim.latitude.toFixed(5);
  const lon = claim.longitude.toFixed(5);
  const acc = claim.location_accuracy_m != null ? ` (±${Math.round(claim.location_accuracy_m)}m)` : "";
  const dist = claim.distance_km != null ? `, ${claim.distance_km.toFixed(2)} km from target` : "";
  const mapUrl = `https://www.openstreetmap.org/?mlat=${encodeURIComponent(lat)}&mlon=${encodeURIComponent(lon)}#map=15/${encodeURIComponent(lat)}/${encodeURIComponent(lon)}`;
  return `<p class="muted" style="margin:0 0 6px;font-size:12.5px"><strong>Device GPS:</strong> <a class="geo-link" href="${mapUrl}" target="_blank" rel="noopener">${lat}, ${lon}</a>${acc}${dist}</p>`;
}

function populateSelect(selectEl, items, labelFn, placeholder) {
  const prev = selectEl.value;
  selectEl.innerHTML = "";
  if (items.length === 0) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = placeholder;
    selectEl.appendChild(opt);
    return;
  }
  for (const item of items) {
    const opt = document.createElement("option");
    opt.value = item.id;
    opt.textContent = labelFn(item);
    selectEl.appendChild(opt);
  }
  if (items.some((i) => String(i.id) === String(prev))) {
    selectEl.value = prev;
  }
}

function syncDoctorSelectForRep(repSelectId, docSelectId) {
  const repId = Number(document.getElementById(repSelectId).value);
  const rep = state.representatives.find((r) => r.id === repId);
  const matchingDocs = rep
    ? state.doctors.filter((d) => d.location_id === rep.location_id)
    : [];
  const placeholder = rep
    ? `No doctors in ${rep.location_name}`
    : "Select a representative first";
  populateSelect(
    document.getElementById(docSelectId),
    matchingDocs,
    (d) => `Dr. ${d.name}`,
    placeholder
  );
}

// --- Modal Focus Trap, Confirm & Lightbox Modals ---

function getFocusableElements(container) {
  return Array.from(
    container.querySelectorAll(
      'a[href], button:not(:disabled), input:not([type="hidden"]):not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])'
    )
  ).filter((el) => el.offsetParent !== null && !el.closest(".hidden"));
}

function openModalDialog(modalEl, initialFocusEl = null, triggerEl = null) {
  if (!modalEl) return;
  const existingIdx = openModalStack.findIndex((entry) => entry.modal === modalEl);
  let trigger = triggerEl;
  if (existingIdx >= 0) {
    if (!trigger) {
      trigger = openModalStack[existingIdx].trigger;
    }
    openModalStack.splice(existingIdx, 1);
  } else if (!trigger) {
    trigger = document.activeElement;
  }
  openModalStack.push({ modal: modalEl, trigger });
  modalEl.classList.remove("hidden");
  document.body.classList.add("modal-open");
  const target = initialFocusEl || getFocusableElements(modalEl)[0];
  if (target && typeof target.focus === "function") {
    target.focus();
  }
}

function closeModalDialog(modalEl) {
  if (!modalEl || modalEl.classList.contains("hidden")) return false;
  modalEl.classList.add("hidden");
  const idx = openModalStack.findIndex((entry) => entry.modal === modalEl);
  let trigger = null;
  if (idx >= 0) {
    trigger = openModalStack[idx].trigger;
    openModalStack.splice(idx, 1);
  }
  if (openModalStack.length === 0) {
    document.body.classList.remove("modal-open");
    if (trigger && typeof trigger.focus === "function" && trigger.isConnected) {
      trigger.focus();
    }
  } else {
    const topEntry = openModalStack[openModalStack.length - 1];
    if (topEntry && !topEntry.modal.contains(document.activeElement)) {
      getFocusableElements(topEntry.modal)[0]?.focus();
    }
  }
  return true;
}

function confirmAction(title, message, triggerEl = null) {
  document.getElementById("confirm-title").textContent = title;
  document.getElementById("confirm-message").textContent = message;
  openModalDialog(
    document.getElementById("confirm-modal"),
    document.getElementById("confirm-cancel"),
    triggerEl
  );
  return new Promise((resolve) => {
    confirmResolver = resolve;
  });
}

function closeConfirm(result) {
  if (!closeModalDialog(document.getElementById("confirm-modal"))) return;
  if (confirmResolver) {
    const resolve = confirmResolver;
    confirmResolver = null;
    resolve(result);
  }
}

function openLightbox(url, title, triggerEl = null) {
  document.getElementById("lightbox-title").textContent = title || "Proof Preview";
  document.getElementById("lightbox-img").src = url;
  document.getElementById("lightbox-open-tab").href = url;
  openModalDialog(
    document.getElementById("lightbox-modal"),
    document.getElementById("close-lightbox"),
    triggerEl
  );
}

function closeLightbox() {
  if (!closeModalDialog(document.getElementById("lightbox-modal"))) return;
  document.getElementById("lightbox-img").src = "";
}

// --- Shared Renderers ---

function renderReportHtml(report) {
  const s = report.summary;
  const rateClass = s.compliance_rate === 100 ? "ok" : s.compliance_rate >= 50 ? "warn" : "bad";

  let html = `
    <div class="kpi-strip">
      <div class="kpi-card">
        <div class="kpi-label">Compliance</div>
        <div class="kpi-value ${rateClass}">${s.compliance_rate}%</div>
        <div class="progress-track"><div class="progress-fill" style="width:${s.compliance_rate}%"></div></div>
      </div>
      <div class="kpi-card"><div class="kpi-label">Required</div><div class="kpi-value">${s.total_requirements}</div></div>
      <div class="kpi-card"><div class="kpi-label">Fulfilled</div><div class="kpi-value ok">${s.fulfilled}</div></div>
      <div class="kpi-card"><div class="kpi-label">Missing</div><div class="kpi-value ${s.missing ? "bad" : ""}">${s.missing}</div></div>
      <div class="kpi-card"><div class="kpi-label">Date Mismatch</div><div class="kpi-value ${s.date_mismatches ? "warn" : ""}">${s.date_mismatches}</div></div>
      <div class="kpi-card"><div class="kpi-label">Partial</div><div class="kpi-value ${s.partial_mismatches ? "warn" : ""}">${s.partial_mismatches}</div></div>
      <div class="kpi-card"><div class="kpi-label">Extra</div><div class="kpi-value">${s.extra}</div></div>
    </div>
  `;

  if (!report.doctors.length) {
    html += `<div class="empty-state">No requirements or verified transactions recorded yet.</div>`;
    return html;
  }

  for (const doc of report.doctors) {
    const allGood =
      doc.fulfilled.length > 0 &&
      doc.missing.length === 0 &&
      doc.date_mismatches.length === 0 &&
      doc.partial_mismatches.length === 0;

    html += `<div class="doctor-audit-card">
      <div class="doctor-audit-header">
        <h2>Dr. ${escapeHtml(doc.doctor)}</h2>
        ${allGood ? `<span class="pill pill-ok">On Track</span>` : ""}
      </div>`;

    if (doc.fulfilled.length) {
      html += `<div class="audit-group"><span class="pill pill-ok">Fulfilled (${doc.fulfilled.length})</span><ul class="audit-list">`;
      for (const item of doc.fulfilled) {
        html += `<li><strong>${escapeHtml(item.medicine)}</strong> — ${item.sample_count} samples (${escapeHtml(item.location)}) on ${escapeHtml(item.date)}</li>`;
      }
      html += `</ul></div>`;
    }
    if (doc.missing.length) {
      html += `<div class="audit-group"><span class="pill pill-bad">Missing (${doc.missing.length})</span><ul class="audit-list">`;
      for (const item of doc.missing) {
        html += `<li><strong>${escapeHtml(item.medicine)}</strong> — ${item.sample_count} samples required on ${escapeHtml(item.date)}</li>`;
      }
      html += `</ul></div>`;
    }
    if (doc.date_mismatches.length) {
      html += `<div class="audit-group"><span class="pill pill-warn">Date Mismatch (${doc.date_mismatches.length})</span><ul class="audit-list">`;
      for (const item of doc.date_mismatches) {
        html += `<li><strong>${escapeHtml(item.medicine)}</strong> (${item.sample_count} samples) — Required ${escapeHtml(item.required_date)}, Delivered ${escapeHtml(item.given_date)}</li>`;
      }
      html += `</ul></div>`;
    }
    if (doc.partial_mismatches.length) {
      html += `<div class="audit-group"><span class="pill pill-warn">Partial Mismatch (${doc.partial_mismatches.length})</span><ul class="audit-list">`;
      for (const item of doc.partial_mismatches) {
        html += `<li><strong>${escapeHtml(item.required.medicine)}</strong> — Required ${item.required.sample_count} on ${escapeHtml(item.required.date)}; Delivered ${item.given.sample_count} on ${escapeHtml(item.given.date)}</li>`;
      }
      html += `</ul></div>`;
    }
    if (doc.extra.length) {
      html += `<div class="audit-group"><span class="pill pill-info">Extra Deliveries (${doc.extra.length})</span><ul class="audit-list">`;
      for (const item of doc.extra) {
        html += `<li><strong>${escapeHtml(item.medicine)}</strong> — ${item.sample_count} samples on ${escapeHtml(item.date)}</li>`;
      }
      html += `</ul></div>`;
    }
    html += `</div>`;
  }
  return html;
}

function renderProofThumb(claim) {
  const isImage = claim.proof_content_type.startsWith("image/");
  if (isImage) {
    return `<div class="proof-thumb">
      <button type="button" class="proof-img-btn" data-action="lightbox" data-url="${escapeHtml(claim.proof_url)}" data-title="${escapeHtml(claim.code)} (${escapeHtml(claim.proof_original_name)})" aria-label="Zoom proof ${escapeHtml(claim.code)}">
        <img src="${escapeHtml(claim.proof_url)}" alt="Proof ${escapeHtml(claim.code)}" />
      </button>
      <span class="proof-filename" title="${escapeHtml(claim.proof_original_name)}">${escapeHtml(claim.proof_original_name)}</span>
    </div>`;
  }
  return `<div class="proof-thumb">
    <p class="muted" style="margin:18px 0 10px">PDF Document</p>
    <a class="btn btn-secondary btn-sm" href="${escapeHtml(claim.proof_url)}" target="_blank" rel="noopener">Open PDF</a>
    <span class="proof-filename" style="margin-top:8px" title="${escapeHtml(claim.proof_original_name)}">${escapeHtml(claim.proof_original_name)}</span>
  </div>`;
}

// --- Manager Rendering ---

function renderManagerDirectory() {
  const q = state.dirSearch.trim().toLowerCase();
  const match = (text) => !q || String(text ?? "").toLowerCase().includes(q);

  const locs = state.locations.filter((l) => match(l.name) || match(l.code));
  const meds = state.medicines.filter((m) => match(m.name) || match(m.code));
  const docs = state.doctors.filter(
    (d) => match(d.name) || match(d.code) || match(d.location_name)
  );
  const reps = state.representatives.filter(
    (r) => match(r.name) || match(r.code) || match(r.location_name) || match(r.email)
  );
  const users = state.users.filter(
    (u) => match(u.email) || match(u.role) || match(u.rep_name)
  );

  document.getElementById("loc-count").textContent = String(locs.length);
  document.getElementById("med-count").textContent = String(meds.length);
  document.getElementById("doc-count").textContent = String(docs.length);
  document.getElementById("rep-count").textContent = String(reps.length);
  document.getElementById("user-count").textContent = String(users.length);

  document.getElementById("list-locations").innerHTML = locs.length
    ? locs
        .map(
          (l) => `<li>
            <span class="entity-primary">
              <span class="code-badge">${escapeHtml(l.code)}</span>${escapeHtml(l.name)}
              ${l.latitude != null && l.longitude != null ? `<span class="muted" style="font-size:11.5px">(${l.latitude.toFixed(2)}, ${l.longitude.toFixed(2)}, ${l.radius_km} km)</span>` : ""}
            </span>
            <button class="btn btn-danger-ghost" data-action="delete" data-resource="locations" data-id="${l.id}" data-label="${escapeHtml(l.name)}">Delete</button>
          </li>`
        )
        .join("")
    : `<li class="muted">${q ? "No matching territories." : "No territories added yet."}</li>`;

  document.getElementById("list-medicines").innerHTML = meds.length
    ? meds
        .map(
          (m) => `<li>
            <span class="entity-primary"><span class="code-badge">${escapeHtml(m.code)}</span>${escapeHtml(m.name)}</span>
            <button class="btn btn-danger-ghost" data-action="delete" data-resource="medicines" data-id="${m.id}" data-label="${escapeHtml(m.name)}">Delete</button>
          </li>`
        )
        .join("")
    : `<li class="muted">${q ? "No matching medicines." : "No medicines added yet."}</li>`;

  document.getElementById("list-doctors").innerHTML = docs.length
    ? docs
        .map(
          (d) => `<li>
            <span class="entity-primary">
              <span class="code-badge">${escapeHtml(d.code)}</span>Dr. ${escapeHtml(d.name)}
              <span class="muted">${escapeHtml(d.location_name)}</span>
              ${d.latitude != null && d.longitude != null ? `<span class="muted" style="font-size:11.5px">(${d.latitude.toFixed(3)}, ${d.longitude.toFixed(3)})</span>` : ""}
            </span>
            <button class="btn btn-danger-ghost" data-action="delete" data-resource="doctors" data-id="${d.id}" data-label="Dr. ${escapeHtml(d.name)}">Delete</button>
          </li>`
        )
        .join("")
    : `<li class="muted">${q ? "No matching doctors." : "No doctors added yet."}</li>`;

  document.getElementById("list-representatives").innerHTML = reps.length
    ? reps
        .map(
          (r) => `<li>
            <span class="entity-primary">
              <span class="code-badge">${escapeHtml(r.code)}</span>
              <strong>${escapeHtml(r.name)}</strong>
              <span class="muted">${escapeHtml(r.location_name)}</span>
              ${r.email ? `<span class="pill pill-info">${escapeHtml(r.email)}</span>` : `<span class="pill pill-neutral">No login</span>`}
            </span>
            <button class="btn btn-danger-ghost" data-action="delete" data-resource="representatives" data-id="${r.id}" data-label="${escapeHtml(r.name)}">Delete</button>
          </li>`
        )
        .join("")
    : `<li class="muted">${q ? "No matching representatives." : "No representatives added yet."}</li>`;

  document.getElementById("list-users").innerHTML = users.length
    ? users
        .map(
          (u) => `<li>
            <span class="entity-primary">
              <strong>${escapeHtml(u.email)}</strong>
              <span class="pill ${u.role === "admin" ? "pill-ok" : u.role === "manager" ? "pill-info" : "pill-neutral"}">${escapeHtml(u.role)}</span>
              ${u.rep_name ? `<span class="muted">Linked to ${escapeHtml(u.rep_name)}</span>` : ""}
            </span>
            ${
              u.id !== state.user.id
                ? `<div class="inline-form">
                    <button type="button" class="btn btn-secondary btn-sm" data-action="reset-password" data-id="${u.id}" data-label="${escapeHtml(u.email)}">Reset password</button>
                    <button class="btn btn-danger-ghost" data-action="delete" data-resource="users" data-id="${u.id}" data-label="${escapeHtml(u.email)}">Delete</button>
                  </div>`
                : `<span class="muted">Signed in</span>`
            }
          </li>`
        )
        .join("")
    : `<li class="muted">No matching accounts.</li>`;

  populateSelect(document.getElementById("doc-loc-select"), state.locations, (l) => l.name, "Add a territory first");
  populateSelect(document.getElementById("rep-loc-select"), state.locations, (l) => l.name, "Add a territory first");
  populateSelect(document.getElementById("req-rep-select"), state.representatives, (r) => `${r.name} (${r.location_name})`, "Add a representative first");
  populateSelect(document.getElementById("tra-rep-select"), state.representatives, (r) => `${r.name} (${r.location_name})`, "Add a representative first");
  populateSelect(document.getElementById("report-rep-select"), state.representatives, (r) => `${r.code} - ${r.name} (${r.location_name})`, "No representatives");
  populateSelect(
    document.getElementById("user-rep-select"),
    state.representatives.filter((r) => !r.email),
    (r) => `${r.code} - ${r.name}`,
    "All reps have accounts"
  );

  syncDoctorSelectForRep("req-rep-select", "req-doc-select");
  syncDoctorSelectForRep("tra-rep-select", "tra-doc-select");
  syncMedicineRows("req-medicine-rows");
  syncMedicineRows("tra-medicine-rows");
}

function updateMedRowRemoveButtons(containerId) {
  const container = document.getElementById(containerId);
  if (!container) return;
  const rows = container.querySelectorAll(".med-row");
  rows.forEach((row) => {
    const btn = row.querySelector(".med-row-remove");
    if (btn) btn.classList.toggle("hidden", rows.length <= 1);
  });
}

function buildMedicineRow(containerId, selectedMedId = "", sampleCount = 10) {
  const row = document.createElement("div");
  row.className = "med-row";

  const select = document.createElement("select");
  select.className = "med-select-item";
  select.setAttribute("aria-label", "Medicine");
  select.required = true;
  populateSelect(select, state.medicines, (m) => m.name, "No medicines available");
  if (selectedMedId) select.value = String(selectedMedId);

  const countWrap = document.createElement("div");
  countWrap.className = "med-count-wrap";

  const countLabel = document.createElement("span");
  countLabel.className = "med-mobile-label";
  countLabel.textContent = "Samples";

  const countInput = document.createElement("input");
  countInput.type = "number";
  countInput.className = "med-count-item";
  countInput.setAttribute("aria-label", "Samples");
  countInput.min = "0";
  countInput.value = String(sampleCount);
  countInput.placeholder = "Samples";
  countInput.required = true;

  countWrap.appendChild(countLabel);
  countWrap.appendChild(countInput);

  const rmBtn = document.createElement("button");
  rmBtn.type = "button";
  rmBtn.className = "btn btn-danger-ghost med-row-remove";
  rmBtn.textContent = "Remove";
  rmBtn.addEventListener("click", () => {
    row.remove();
    updateMedRowRemoveButtons(containerId);
  });

  row.appendChild(select);
  row.appendChild(countWrap);
  row.appendChild(rmBtn);
  return row;
}

function syncMedicineRows(containerId) {
  const container = document.getElementById(containerId);
  if (!container) return;
  const existing = container.querySelectorAll(".med-row");
  if (existing.length === 0) {
    container.appendChild(buildMedicineRow(containerId, "", 10));
    updateMedRowRemoveButtons(containerId);
    return;
  }
  existing.forEach((row) => {
    const sel = row.querySelector(".med-select-item");
    if (sel) populateSelect(sel, state.medicines, (m) => m.name, "No medicines available");
  });
  updateMedRowRemoveButtons(containerId);
}

function renderDeliveryTable(tbodyId, countId, rows, resource, query) {
  const q = query.trim().toLowerCase();
  const filtered = q
    ? rows.filter(
        (r) =>
          r.code.toLowerCase().includes(q) ||
          r.rep_name.toLowerCase().includes(q) ||
          r.doctor_name.toLowerCase().includes(q) ||
          r.medicine_name.toLowerCase().includes(q) ||
          r.location_name.toLowerCase().includes(q)
      )
    : rows;

  document.getElementById(countId).textContent = String(filtered.length);
  const tbody = document.getElementById(tbodyId);
  if (!filtered.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="muted" style="text-align:center;padding:24px">No matching records.</td></tr>`;
    return;
  }
  tbody.innerHTML = filtered
    .map(
      (row) => `<tr>
        <td data-label="Code"><span class="code-badge">${escapeHtml(row.code)}</span></td>
        <td data-label="Representative"><strong>${escapeHtml(row.rep_name)}</strong></td>
        <td data-label="Doctor">Dr. ${escapeHtml(row.doctor_name)}</td>
        <td data-label="Medicine">${escapeHtml(row.medicine_name)}</td>
        <td data-label="Samples" class="num">${row.sample_count}</td>
        <td data-label="Territory">${escapeHtml(row.location_name)}</td>
        <td data-label="Date">${escapeHtml(row.date)}</td>
        <td class="num table-action-cell"><button class="btn btn-danger-ghost" data-action="delete" data-resource="${resource}" data-id="${row.id}" data-label="${escapeHtml(row.code)}">Delete</button></td>
      </tr>`
    )
    .join("");
}

function renderManagerClaims() {
  const container = document.getElementById("manager-claims-list");
  const q = state.claimSearch.trim().toLowerCase();
  const geo = state.claimGeoFilter;
  const visible = state.claims.filter((c) => {
    if (geo && c.location_status !== geo) return false;
    if (!q) return true;
    return (
      c.code.toLowerCase().includes(q) ||
      c.rep_name.toLowerCase().includes(q) ||
      c.doctor_name.toLowerCase().includes(q) ||
      c.medicine_name.toLowerCase().includes(q) ||
      c.location_name.toLowerCase().includes(q)
    );
  });

  const summaryEl = document.getElementById("claims-visible-count");
  if (summaryEl) {
    summaryEl.textContent =
      visible.length === state.claims.length
        ? `${visible.length} submissions`
        : `Showing ${visible.length} of ${state.claims.length}`;
  }

  if (!visible.length) {
    container.innerHTML = `<div class="empty-state">${
      state.claims.length
        ? "No submissions match your current search or GPS filter."
        : "No submissions in this view."
    }</div>`;
    return;
  }

  container.innerHTML = visible
    .map((c) => {
      const hasDiff =
        c.sample_count !== c.required_sample_count || c.delivery_date !== c.required_date;

      const footerHtml =
        c.status === "pending"
          ? `<div class="review-bar">
              <input type="text" id="review-note-${c.id}" aria-label="Review note for ${escapeHtml(c.code)}" placeholder="Optional review note (or reason for rejection)" />
              <button class="btn btn-approve" data-action="review" data-id="${c.id}" data-decision="approved">Approve &amp; Log</button>
              <button class="btn btn-danger-ghost" data-action="review" data-id="${c.id}" data-decision="rejected">Reject</button>
            </div>`
          : `<div class="review-bar" style="justify-content:space-between">
              <span class="muted">
                Reviewed by <strong>${escapeHtml(c.reviewed_by_email || "manager")}</strong>${c.review_notes ? `: "${escapeHtml(c.review_notes)}"` : ""}
              </span>
              ${c.transaction_code ? `<span class="code-badge">Logged ${escapeHtml(c.transaction_code)}</span>` : ""}
            </div>`;

      return `<div class="claim-card">
        <div class="claim-layout">
          <div>
            <div class="claim-top">
              <span class="code-badge">${escapeHtml(c.code)}</span>
              ${statusPill(c.status)}
              ${geoPill(c)}
              <span class="claim-heading">${escapeHtml(c.rep_name)} to Dr. ${escapeHtml(c.doctor_name)}</span>
              <span class="muted">(${escapeHtml(c.location_name)})</span>
            </div>

            <div class="diff-grid">
              <div class="diff-box">
                <div class="diff-label">Assigned requirement (${escapeHtml(c.requirement_code)})</div>
                <div><strong>${escapeHtml(c.medicine_name)}</strong></div>
                <div>${c.required_sample_count} samples on ${escapeHtml(c.required_date)}</div>
              </div>
              <div class="diff-box ${hasDiff ? "mismatch" : ""}">
                <div class="diff-label">Claimed delivery (${hasDiff ? "differs from requirement" : "exact match"})</div>
                <div><strong>${escapeHtml(c.medicine_name)}</strong></div>
                <div>${c.sample_count} samples on ${escapeHtml(c.delivery_date)}</div>
              </div>
            </div>

            ${renderGeoDetails(c)}
            ${c.notes ? `<p class="muted" style="margin:0;font-size:13px"><strong>Rep Notes:</strong> ${escapeHtml(c.notes)}</p>` : ""}
            ${footerHtml}
          </div>
          ${renderProofThumb(c)}
        </div>
      </div>`;
    })
    .join("");
}

async function loadManagerClaims() {
  const token = ++claimsReqToken;
  let filtered;
  let pending;
  if (state.claimFilter === "pending") {
    filtered = await api("/api/claims?status=pending");
    pending = filtered;
  } else {
    const query = state.claimFilter ? `?status=${encodeURIComponent(state.claimFilter)}` : "";
    [filtered, pending] = await Promise.all([
      api(`/api/claims${query}`),
      api("/api/claims?status=pending"),
    ]);
  }
  if (token !== claimsReqToken) return;
  state.claims = filtered;
  const pill = document.getElementById("pending-count-pill");
  if (pending.length > 0) {
    pill.textContent = String(pending.length);
    pill.classList.remove("hidden");
  } else {
    pill.classList.add("hidden");
  }
  renderManagerClaims();
}

function buildDateRangeQuery(fromId, toId) {
  const fromVal = document.getElementById(fromId)?.value;
  const toVal = document.getElementById(toId)?.value;
  if (fromVal && toVal && fromVal > toVal) {
    throw new Error("Start date cannot be after end date.");
  }
  const params = new URLSearchParams();
  if (fromVal) params.set("date_from", fromVal);
  if (toVal) params.set("date_to", toVal);
  const qs = params.toString();
  return qs ? `?${qs}` : "";
}

async function loadManagerReport() {
  const token = ++reportReqToken;
  const container = document.getElementById("report-content");
  const repId = document.getElementById("report-rep-select").value;
  if (!repId) {
    container.innerHTML = `<div class="empty-state">Add a representative in Directory &amp; access to view compliance reports.</div>`;
    return;
  }
  container.innerHTML = `<div class="empty-state">Loading compliance report...</div>`;
  try {
    const qs = buildDateRangeQuery("report-date-from", "report-date-to");
    const report = await api(`/api/reports/${repId}${qs}`);
    if (token !== reportReqToken) return;
    container.innerHTML = renderReportHtml(report);
  } catch (err) {
    if (token !== reportReqToken) return;
    container.innerHTML = `<div class="callout callout-bad">Could not load compliance report: ${escapeHtml(err.message)}</div>`;
  }
}

async function refreshManager() {
  const isAdmin = state.user && state.user.role === "admin";
  const [locations, medicines, doctors, representatives, transactions, requirements, users] =
    await Promise.all([
      api("/api/locations"),
      api("/api/medicines"),
      api("/api/doctors"),
      api("/api/representatives"),
      api("/api/transactions"),
      api("/api/requirements"),
      isAdmin ? api("/api/users") : Promise.resolve([]),
    ]);
  Object.assign(state, { locations, medicines, doctors, representatives, transactions, requirements, users });
  if (!state.user || (state.user.role !== "admin" && state.user.role !== "manager")) {
    return;
  }
  renderManagerDirectory();
  renderDeliveryTable("table-requirements", "req-total-count", state.requirements, "requirements", state.reqSearch);
  renderDeliveryTable("table-transactions", "tra-total-count", state.transactions, "transactions", state.traSearch);
  await Promise.all([
    loadManagerClaims(),
    loadManagerReport(),
    isAdmin ? loadBugReports() : Promise.resolve(),
  ]);
}

function renderBugReports() {
  const container = document.getElementById("admin-bugs-list");
  if (!container) return;
  if (!state.bugReports.length) {
    container.innerHTML = `<div class="empty-state">No bug reports in this view.</div>`;
    return;
  }

  const statusMap = {
    open: ["pill-bad", "Open"],
    in_progress: ["pill-warn", "In progress"],
    resolved: ["pill-ok", "Resolved"],
  };

  container.innerHTML = state.bugReports
    .map((b) => {
      const [cls, label] = statusMap[b.status] || ["pill-neutral", b.status];
      const surfaceLabel = b.surface === "app" ? "Installed app" : "Website";
      let mediaHtml = "";
      if (b.attachment_url && b.attachment_content_type) {
        if (b.attachment_content_type.startsWith("image/")) {
          mediaHtml = `<div class="proof-thumb">
            <button type="button" class="proof-img-btn" data-action="lightbox" data-url="${escapeHtml(b.attachment_url)}" data-title="${escapeHtml(b.code)} (${escapeHtml(b.attachment_original_name || "screenshot")})" aria-label="Zoom screenshot ${escapeHtml(b.code)}">
              <img src="${escapeHtml(b.attachment_url)}" alt="Bug attachment ${escapeHtml(b.code)}" />
            </button>
            <span class="proof-filename">${escapeHtml(b.attachment_original_name || "screenshot")}</span>
          </div>`;
        } else {
          mediaHtml = `<div class="proof-thumb">
            <video controls preload="metadata" style="width:100%;max-height:160px;border-radius:var(--radius-sm);background:#000" src="${escapeHtml(b.attachment_url)}"></video>
            <a class="btn btn-secondary btn-sm" style="margin-top:6px" href="${escapeHtml(b.attachment_url)}" target="_blank" rel="noopener">Open video</a>
          </div>`;
        }
      }

      return `<div class="claim-card">
        <div class="claim-layout" style="${mediaHtml ? "" : "grid-template-columns:minmax(0, 1fr)"}">
          <div>
            <div class="claim-top">
              <span class="code-badge">${escapeHtml(b.code)}</span>
              <span class="pill ${cls}">${escapeHtml(label)}</span>
              <span class="pill pill-info">${escapeHtml(surfaceLabel)}</span>
              <span class="claim-heading">${escapeHtml(b.reporter_email)} (${escapeHtml(b.reporter_role)})</span>
            </div>
            <p class="muted" style="margin:0 0 8px;font-size:12.5px"><strong>Device:</strong> ${escapeHtml(b.device_info)}</p>
            <p style="margin:0 0 12px;white-space:pre-wrap;overflow-wrap:anywhere">${escapeHtml(b.description)}</p>
            <div class="review-bar" style="justify-content:space-between">
              <span class="muted" style="font-size:12px">Submitted ${escapeHtml(b.created_at.slice(0, 19).replace("T", " "))} UTC</span>
              <div class="inline-form">
                ${b.status !== "open" ? `<button class="btn btn-secondary btn-sm" data-action="bug-status" data-id="${b.id}" data-status="open">Reopen</button>` : ""}
                ${b.status !== "in_progress" ? `<button class="btn btn-secondary btn-sm" data-action="bug-status" data-id="${b.id}" data-status="in_progress">Mark in progress</button>` : ""}
                ${b.status !== "resolved" ? `<button class="btn btn-approve btn-sm" data-action="bug-status" data-id="${b.id}" data-status="resolved">Mark resolved</button>` : ""}
              </div>
            </div>
          </div>
          ${mediaHtml}
        </div>
      </div>`;
    })
    .join("");
}

async function loadBugReports() {
  const token = ++bugsReqToken;
  let filtered;
  let openList;
  if (state.bugFilter === "open") {
    filtered = await api("/api/bug-reports?status=open");
    openList = filtered;
  } else {
    const query = state.bugFilter ? `?status=${encodeURIComponent(state.bugFilter)}` : "";
    [filtered, openList] = await Promise.all([
      api(`/api/bug-reports${query}`),
      api("/api/bug-reports?status=open"),
    ]);
  }
  if (token !== bugsReqToken) return;
  state.bugReports = filtered;
  const pill = document.getElementById("open-bugs-pill");
  if (pill) {
    if (openList.length > 0) {
      pill.textContent = String(openList.length);
      pill.classList.remove("hidden");
    } else {
      pill.classList.add("hidden");
    }
  }
  renderBugReports();
}

// --- Representative Rendering ---

function renderRepSummary() {
  const el = document.getElementById("rep-quick-summary");
  const total = state.repRequirements.length;
  const approved = state.repRequirements.filter((r) => r.claim_status === "approved").length;
  const pending = state.repRequirements.filter((r) => r.claim_status === "pending").length;
  const actionNeeded = state.repRequirements.filter(
    (r) => r.claim_status === "unclaimed" || r.claim_status === "rejected"
  ).length;
  const rate = state.repReport ? state.repReport.summary.compliance_rate : 0;

  el.innerHTML = `
    <div class="kpi-strip">
      <div class="kpi-card">
        <div class="kpi-label">Compliance</div>
        <div class="kpi-value ${rate === 100 ? "ok" : rate >= 50 ? "warn" : "bad"}">${rate}%</div>
        <div class="progress-track"><div class="progress-fill" style="width:${rate}%"></div></div>
      </div>
      <div class="kpi-card"><div class="kpi-label">Assigned</div><div class="kpi-value">${total}</div></div>
      <div class="kpi-card"><div class="kpi-label">Action Needed</div><div class="kpi-value ${actionNeeded ? "warn" : ""}">${actionNeeded}</div></div>
      <div class="kpi-card"><div class="kpi-label">Pending Review</div><div class="kpi-value">${pending}</div></div>
      <div class="kpi-card"><div class="kpi-label">Approved</div><div class="kpi-value ok">${approved}</div></div>
    </div>
  `;
}

function renderRepRequirements() {
  const container = document.getElementById("rep-requirements-list");
  const filtered = state.repRequirements.filter((r) => {
    if (state.repReqFilter === "action") {
      return r.claim_status === "unclaimed" || r.claim_status === "rejected";
    }
    if (state.repReqFilter === "pending") return r.claim_status === "pending";
    if (state.repReqFilter === "approved") return r.claim_status === "approved";
    return true;
  });

  if (!filtered.length) {
    container.innerHTML = `<div class="empty-state">${
      state.repRequirements.length
        ? "No requirements in this filter."
        : "No requirements assigned to you yet."
    }</div>`;
    return;
  }

  container.innerHTML = `<div class="table-wrap"><table class="responsive-table">
    <thead>
      <tr>
        <th>Code</th>
        <th>Doctor</th>
        <th>Medicine</th>
        <th class="num">Samples</th>
        <th>Required date</th>
        <th>Status</th>
        <th></th>
      </tr>
    </thead>
    <tbody>
      ${filtered
        .map((req) => {
          const canSubmit = req.claim_status === "unclaimed" || req.claim_status === "rejected";
          const noteHtml =
            req.claim_status === "rejected" && req.latest_review_notes
              ? `<div class="callout callout-bad" style="margin-top:6px">Rejected: ${escapeHtml(req.latest_review_notes)}</div>`
              : "";
          return `<tr>
            <td data-label="Code"><span class="code-badge">${escapeHtml(req.code)}</span></td>
            <td data-label="Doctor"><div><strong>Dr. ${escapeHtml(req.doctor_name)}</strong><div class="muted" style="font-size:12px">${escapeHtml(req.location_name)}</div></div></td>
            <td data-label="Medicine">${escapeHtml(req.medicine_name)}</td>
            <td data-label="Samples" class="num">${req.sample_count}</td>
            <td data-label="Required Date">${escapeHtml(req.date)}</td>
            <td data-label="Status"><div>${statusPill(req.claim_status)}${noteHtml}</div></td>
            <td class="num table-action-cell">
              ${
                canSubmit
                  ? `<button class="btn btn-primary btn-sm" data-action="open-claim" data-id="${req.id}">${
                      req.claim_status === "rejected" ? "Resubmit Proof" : "Submit Proof"
                    }</button>`
                  : `<span class="muted">—</span>`
              }
            </td>
          </tr>`;
        })
        .join("")}
    </tbody>
  </table></div>`;
}

function renderRepClaims() {
  const container = document.getElementById("rep-claims-list");
  if (!state.repClaims.length) {
    container.innerHTML = `<div class="empty-state">You haven't submitted any delivery proofs yet.</div>`;
    return;
  }

  container.innerHTML = state.repClaims
    .map(
      (c) => `<div class="claim-card">
        <div class="claim-layout">
          <div>
            <div class="claim-top">
              <span class="code-badge">${escapeHtml(c.code)}</span>
              ${statusPill(c.status)}
              ${geoPill(c)}
              <span class="claim-heading">Dr. ${escapeHtml(c.doctor_name)} (${escapeHtml(c.medicine_name)})</span>
            </div>
            <div class="diff-grid">
              <div class="diff-box">
                <div class="diff-label">Requirement (${escapeHtml(c.requirement_code)})</div>
                <div>${c.required_sample_count} samples on ${escapeHtml(c.required_date)}</div>
              </div>
              <div class="diff-box">
                <div class="diff-label">Your claim</div>
                <div>${c.sample_count} samples on ${escapeHtml(c.delivery_date)}</div>
              </div>
            </div>
            ${renderGeoDetails(c)}
            ${c.notes ? `<p class="muted" style="margin:0 0 6px;font-size:13px"><strong>Your Notes:</strong> ${escapeHtml(c.notes)}</p>` : ""}
            ${c.review_notes ? `<p style="margin:0 0 6px;font-size:13px"><strong>Manager Feedback:</strong> ${escapeHtml(c.review_notes)}</p>` : ""}
            ${c.transaction_code ? `<span class="code-badge">Verified ${escapeHtml(c.transaction_code)}</span>` : ""}
          </div>
          ${renderProofThumb(c)}
        </div>
      </div>`
    )
    .join("");
}

let isSyncingOfflineClaims = false;

async function updateOfflineQueueBanner() {
  const bar = document.getElementById("rep-offline-queue-bar");
  const textEl = document.getElementById("rep-offline-queue-text");
  if (!bar || !textEl || !window.RepOffline) return;
  if (!state.user || state.user.role !== "rep" || state.user.rep_id == null) {
    bar.classList.add("hidden");
    textEl.textContent = "";
    return;
  }
  const repId = state.user.rep_id;
  const count = await window.RepOffline.countQueuedClaims(repId);
  if (!state.user || state.user.role !== "rep" || state.user.rep_id !== repId) {
    bar.classList.add("hidden");
    textEl.textContent = "";
    return;
  }
  if (count > 0) {
    textEl.textContent = `${count} offline delivery proof${count === 1 ? "" : "s"} queued locally and ready to upload.`;
    bar.classList.remove("hidden");
  } else {
    bar.classList.add("hidden");
    textEl.textContent = "";
  }
}

async function syncOfflineClaims() {
  if (
    isSyncingOfflineClaims ||
    !window.RepOffline ||
    !state.user ||
    state.user.role !== "rep" ||
    state.user.rep_id == null ||
    !navigator.onLine
  ) {
    return 0;
  }
  // Set lock synchronously before first await so concurrent online/retry/init calls cannot race
  isSyncingOfflineClaims = true;
  let synced = 0;
  try {
    const repId = state.user.rep_id;
    const queued = await window.RepOffline.listQueuedClaims(repId);
    if (!queued.length) {
      return 0;
    }
    for (const item of queued) {
      if (!state.user || state.user.role !== "rep" || state.user.rep_id !== repId) {
        break;
      }
      const rawData = item.proof_buffer || item.proof_blob;
      if (!rawData || (rawData.byteLength !== undefined && rawData.byteLength === 0) || (rawData.size !== undefined && rawData.size === 0)) {
        await window.RepOffline.removeQueuedClaim(item.id);
        showToast("Dropped corrupted offline proof without image data.", "error");
        continue;
      }
      const fd = new FormData();
      fd.set("items_json", item.items_json);
      fd.set("delivery_date", item.delivery_date);
      fd.set("notes", item.notes || "");
      if (item.latitude != null) fd.set("latitude", String(item.latitude));
      if (item.longitude != null) fd.set("longitude", String(item.longitude));
      if (item.location_accuracy_m != null) {
        fd.set("location_accuracy_m", String(item.location_accuracy_m));
      }
      const proofFile = new File([rawData], item.proof_name || "proof.jpg", {
        type: item.proof_type || "image/jpeg",
      });
      fd.set("proof", proofFile);
      try {
        await api("/api/rep/claims/batch", { method: "POST", body: fd });
        await window.RepOffline.removeQueuedClaim(item.id);
        synced += 1;
      } catch (err) {
        // Keep queued proof intact on network, auth, rate-limit, or transient 5xx failures
        const isTransientOrAuth =
          err.isNetworkError || err.status === 401 || err.status === 429 || (err.status ?? 0) >= 500;
        if (isTransientOrAuth) {
          if (err.status === 401 && state.user) {
            showToast("Session expired — sign in again to finish syncing offline proofs.", "error");
          }
          break;
        }
        // Deterministic validation/conflict error (400/404/409/422): drop unrecoverable item
        await window.RepOffline.removeQueuedClaim(item.id);
        showToast(`Offline submission could not be synced: ${err.message}`, "error");
      }
    }
    if (synced > 0 && state.user && state.user.role === "rep" && state.user.rep_id === repId) {
      showToast(`Synced ${synced} offline delivery proof${synced === 1 ? "" : "s"}.`);
      try {
        await refreshRep();
      } catch (err) {
        showToast(err.message || "Could not refresh submissions after sync.", "error");
      }
    }
  } finally {
    isSyncingOfflineClaims = false;
    await updateOfflineQueueBanner();
  }
  return synced;
}

async function loadRepReport() {
  if (!state.user || !state.user.rep_id) return;
  const container = document.getElementById("rep-report-content");
  const qs = buildDateRangeQuery("rep-report-date-from", "rep-report-date-to");
  const report = await api(`/api/reports/${state.user.rep_id}${qs}`);
  state.repReport = report;
  container.innerHTML = renderReportHtml(report);
}

async function refreshRep() {
  const [repRequirements, repClaims] = await Promise.all([
    api("/api/rep/requirements"),
    api("/api/rep/claims"),
  ]);
  state.repRequirements = repRequirements;
  state.repClaims = repClaims;
  renderRepSummary();
  renderRepRequirements();
  renderRepClaims();
  try {
    await loadRepReport();
  } catch (err) {
    document.getElementById("rep-report-content").innerHTML =
      `<div class="callout callout-bad">${escapeHtml(err.message)}</div>`;
  }
  await updateOfflineQueueBanner();
}

// --- Claim Modal & Dropzone ---

function resetDropzone() {
  if (previewObjectUrl) {
    URL.revokeObjectURL(previewObjectUrl);
    previewObjectUrl = null;
  }
  document.getElementById("claim-proof-file").value = "";
  document.getElementById("dropzone-placeholder").classList.remove("hidden");
  const preview = document.getElementById("dropzone-preview");
  preview.innerHTML = "";
  preview.classList.add("hidden");
}

function updateDropzonePreview(file) {
  const placeholder = document.getElementById("dropzone-placeholder");
  const preview = document.getElementById("dropzone-preview");
  if (!file) {
    resetDropzone();
    return;
  }
  if (previewObjectUrl) {
    URL.revokeObjectURL(previewObjectUrl);
    previewObjectUrl = null;
  }
  placeholder.classList.add("hidden");
  preview.classList.remove("hidden");

  if (file.type.startsWith("image/")) {
    previewObjectUrl = URL.createObjectURL(file);
    preview.innerHTML = `<img src="${previewObjectUrl}" alt="Selected proof" /><div class="proof-filename">${escapeHtml(file.name)} (${Math.round(file.size / 1024)} KB)</div>`;
  } else {
    preview.innerHTML = `<div style="font-weight:600">${escapeHtml(file.name)}</div><div class="dropzone-hint">${Math.round(file.size / 1024)} KB, PDF ready to upload</div>`;
  }
}

function resetGeoCapture() {
  geoRequestToken += 1;
  document.getElementById("claim-latitude").value = "";
  document.getElementById("claim-longitude").value = "";
  document.getElementById("claim-accuracy").value = "";
  const statusEl = document.getElementById("claim-geo-status");
  statusEl.className = "callout callout-neutral";
  statusEl.textContent = "Location not captured yet.";
}

function captureDeviceLocation() {
  const token = ++geoRequestToken;
  const statusEl = document.getElementById("claim-geo-status");
  if (!navigator.geolocation) {
    statusEl.className = "callout callout-bad";
    statusEl.textContent = "Geolocation is not supported by this browser.";
    return;
  }
  statusEl.className = "callout callout-neutral";
  statusEl.textContent = "Acquiring device GPS...";
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      if (token !== geoRequestToken) return;
      const { latitude, longitude, accuracy } = pos.coords;
      document.getElementById("claim-latitude").value = String(latitude);
      document.getElementById("claim-longitude").value = String(longitude);
      document.getElementById("claim-accuracy").value = accuracy != null ? String(accuracy) : "";
      statusEl.className = "callout callout-neutral";
      statusEl.textContent = `GPS captured: ${latitude.toFixed(5)}, ${longitude.toFixed(5)} (±${Math.round(accuracy || 0)}m)`;
    },
    (err) => {
      if (token !== geoRequestToken) return;
      statusEl.className = "callout callout-bad";
      statusEl.textContent = `Could not capture GPS: ${err.message}`;
    },
    { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 }
  );
}

function openClaimModal(requirementId, triggerEl = null) {
  const req = state.repRequirements.find((r) => r.id === requirementId);
  if (!req) return;

  // Group all actionable medicines assigned for this same doctor visit (same doctor + required date)
  const visitReqs = state.repRequirements.filter(
    (r) =>
      r.doctor_id === req.doctor_id &&
      r.date === req.date &&
      (r.claim_status === "unclaimed" || r.claim_status === "rejected")
  );
  const itemsToRender = visitReqs.length ? visitReqs : [req];

  document.getElementById("claim-delivery-date").value = req.date;
  document.getElementById("claim-notes").value = "";
  resetDropzone();
  resetGeoCapture();

  const itemsContainer = document.getElementById("claim-visit-items");
  itemsContainer.innerHTML = itemsToRender
    .map(
      (item) => `<div class="med-row claim-visit-row" data-req-id="${item.id}">
        <label class="inline-form" style="gap:8px;margin:0;cursor:pointer">
          <input type="checkbox" class="claim-item-check" style="width:auto" checked />
          <span><strong>${escapeHtml(item.medicine_name)}</strong> <span class="muted">(${escapeHtml(item.code)}, target ${item.sample_count})</span></span>
        </label>
        <input type="number" class="claim-item-count" min="0" value="${item.sample_count}" placeholder="Qty" aria-label="Samples for ${escapeHtml(item.medicine_name)}" required />
      </div>`
    )
    .join("");
  itemsContainer.querySelectorAll(".claim-visit-row").forEach((row) => {
    const chk = row.querySelector(".claim-item-check");
    const cnt = row.querySelector(".claim-item-count");
    if (chk && cnt) {
      chk.addEventListener("change", () => {
        cnt.disabled = !chk.checked;
      });
    }
  });

  const medLabel =
    itemsToRender.length === 1
      ? `<strong>${escapeHtml(req.medicine_name)}</strong>`
      : `<strong>${itemsToRender.length} medicines</strong>`;
  document.getElementById("claim-modal-summary").innerHTML =
    `Visit to <strong>Dr. ${escapeHtml(req.doctor_name)}</strong> (${escapeHtml(req.location_name)}) on <strong>${escapeHtml(req.date)}</strong> for ${medLabel}. One proof photo and GPS capture covers all selected medicines.`;
  openModalDialog(
    document.getElementById("claim-modal"),
    document.getElementById("claim-delivery-date"),
    triggerEl
  );
  captureDeviceLocation();
}

function closeClaimModal() {
  if (!closeModalDialog(document.getElementById("claim-modal"))) return;
  resetDropzone();
  resetGeoCapture();
}

// --- Session & Shell ---

function showShell(mode) {
  document.getElementById("view-loading").classList.add("hidden");
  document.getElementById("view-login").classList.toggle("hidden", mode !== "login");
  document.getElementById("view-app").classList.toggle("hidden", mode === "login");
  const isStaffMode = mode === "manager" || mode === "admin";
  document.getElementById("nav-manager").classList.toggle("hidden", !isStaffMode);
  document.getElementById("workspace-manager").classList.toggle("hidden", !isStaffMode);
  document.getElementById("nav-rep").classList.toggle("hidden", mode !== "rep");
  document.getElementById("workspace-rep").classList.toggle("hidden", mode !== "rep");

  const dirNavBtn = document.getElementById("nav-directory-btn");
  if (dirNavBtn) {
    dirNavBtn.classList.toggle("hidden", mode !== "admin");
  }
  const bugsNavBtn = document.getElementById("nav-bugs-btn");
  if (bugsNavBtn) {
    bugsNavBtn.classList.toggle("hidden", mode !== "admin");
  }
  const docsLink = document.querySelector(".sidebar-link");
  if (docsLink) {
    docsLink.classList.toggle("hidden", mode !== "admin");
  }

  // Always reset to the default tab for the active workspace so stale tabs never leak across roles
  if (isStaffMode) {
    document.querySelectorAll('.nav-item[data-scope="manager"]').forEach((b) => {
      b.classList.remove("active");
      b.removeAttribute("aria-current");
    });
    document.querySelectorAll('.panel[data-scope="manager"]').forEach((p) => p.classList.remove("active"));
    const defaultBtn = document.querySelector('.nav-item[data-scope="manager"][data-tab="reviews"]');
    defaultBtn?.classList.add("active");
    defaultBtn?.setAttribute("aria-current", "page");
    document.getElementById("manager-tab-reviews")?.classList.add("active");
  } else if (mode === "rep") {
    document.querySelectorAll('.nav-item[data-scope="rep"]').forEach((b) => {
      b.classList.remove("active");
      b.removeAttribute("aria-current");
    });
    document.querySelectorAll('.panel[data-scope="rep"]').forEach((p) => p.classList.remove("active"));
    const defaultRepBtn = document.querySelector('.nav-item[data-scope="rep"][data-tab="my-requirements"]');
    defaultRepBtn?.classList.add("active");
    defaultRepBtn?.setAttribute("aria-current", "page");
    document.getElementById("rep-tab-my-requirements")?.classList.add("active");
  }

  if (state.user) {
    const role = state.user.role;
    const roleTitles = { admin: "Admin Console", manager: "Manager Console", rep: "Rep Portal" };
    const roleLabels = { admin: "Admin", manager: "Manager", rep: state.user.rep_name };
    document.getElementById("sidebar-role-label").textContent = roleTitles[role] || "Workspace";
    document.getElementById("user-avatar").textContent = state.user.email.slice(0, 1).toUpperCase();
    document.getElementById("user-name").textContent = state.user.email;
    document.getElementById("user-role").textContent = roleLabels[role] || role;
  }
}

async function initSession() {
  try {
    state.user = await api("/api/auth/me");
    if (state.user.role === "admin" || state.user.role === "manager") {
      showShell(state.user.role);
      await refreshManager();
    } else {
      showShell("rep");
      await refreshRep();
      await syncOfflineClaims();
    }
  } catch (err) {
    if (err.status === 401 || !state.user) {
      state.user = null;
      showShell("login");
    } else {
      showToast(err.message || "Could not load workspace data.", "error");
    }
  }
}

// --- Event Listeners ---

document.addEventListener("click", async (event) => {
  const trigger = event.target.closest("[data-action]");
  if (!trigger) return;

  const action = trigger.dataset.action;

  if (action === "lightbox") {
    openLightbox(trigger.dataset.url, trigger.dataset.title, trigger);
    return;
  }

  if (action === "open-claim") {
    openClaimModal(Number(trigger.dataset.id), trigger);
    return;
  }

  if (action === "reset-password") {
    openResetPasswordModal(Number(trigger.dataset.id), trigger.dataset.label || "user", trigger);
    return;
  }

  if (action === "delete") {
    const resource = trigger.dataset.resource;
    const id = Number(trigger.dataset.id);
    const label = trigger.dataset.label || `#${id}`;
    const ok = await confirmAction(
      "Confirm deletion",
      `Are you sure you want to delete "${label}"? This action cannot be undone.`,
      trigger
    );
    if (!ok) return;
    await withBusy(trigger, "Deleting...", async () => {
      try {
        await api(`/api/${resource}/${id}`, { method: "DELETE" });
        showToast(`Deleted ${label}.`);
        await refreshManager();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
    return;
  }

  if (action === "bug-status") {
    const bugId = Number(trigger.dataset.id);
    const nextStatus = trigger.dataset.status;
    await withBusy(trigger, "Updating...", async () => {
      try {
        await api(`/api/bug-reports/${bugId}`, {
          method: "PATCH",
          body: JSON.stringify({ status: nextStatus }),
        });
        showToast("Bug report status updated.");
        await loadBugReports();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
    return;
  }

  if (action === "review") {
    const claimId = Number(trigger.dataset.id);
    const decision = trigger.dataset.decision;
    const noteInput = document.getElementById(`review-note-${claimId}`);
    const review_notes = noteInput ? noteInput.value : "";
    await withBusy(trigger, decision === "approved" ? "Approving..." : "Rejecting...", async () => {
      try {
        await api(`/api/claims/${claimId}/review`, {
          method: "POST",
          body: JSON.stringify({ decision, review_notes }),
        });
        showToast(
          decision === "approved"
            ? "Claim approved and transaction logged."
            : "Claim rejected."
        );
        await refreshManager();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  }
});

function closeTopModal() {
  const top = openModalStack[openModalStack.length - 1]?.modal;
  if (!top) return;
  switch (top.id) {
    case "claim-modal":
      closeClaimModal();
      break;
    case "bug-modal":
      closeBugModal();
      break;
    case "password-modal":
      closePasswordModal();
      break;
    case "reset-password-modal":
      closeResetPasswordModal();
      break;
    case "install-modal":
      closeInstallModal();
      break;
    case "lightbox-modal":
      closeLightbox();
      break;
    case "confirm-modal":
      closeConfirm(false);
      break;
    default:
      closeModalDialog(top);
  }
}

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    closeTopModal();
    return;
  }
  if (event.key === "Tab" && openModalStack.length > 0) {
    const activeModal = openModalStack[openModalStack.length - 1].modal;
    const focusables = getFocusableElements(activeModal);
    if (!focusables.length) return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    if (event.shiftKey && (document.activeElement === first || !activeModal.contains(document.activeElement))) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && (document.activeElement === last || !activeModal.contains(document.activeElement))) {
      event.preventDefault();
      first.focus();
    }
  }
});

document.querySelectorAll(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => {
    const scope = btn.dataset.scope;
    document.querySelectorAll(`.nav-item[data-scope="${scope}"]`).forEach((b) => {
      b.classList.remove("active");
      b.removeAttribute("aria-current");
    });
    document.querySelectorAll(`.panel[data-scope="${scope}"]`).forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    btn.setAttribute("aria-current", "page");
    document.getElementById(`${scope}-tab-${btn.dataset.tab}`).classList.add("active");
  });
});

document.getElementById("claims-segmented").addEventListener("click", (event) => {
  const btn = event.target.closest(".seg-btn");
  if (!btn) return;
  document.querySelectorAll("#claims-segmented .seg-btn").forEach((b) => {
    b.classList.remove("active");
    b.setAttribute("aria-pressed", "false");
  });
  btn.classList.add("active");
  btn.setAttribute("aria-pressed", "true");
  state.claimFilter = btn.dataset.status;
  loadManagerClaims().catch((err) => showToast(err.message, "error"));
});

document.getElementById("toggle-password").addEventListener("click", (e) => {
  const input = document.getElementById("login-password");
  const showing = input.type === "password";
  input.type = showing ? "text" : "password";
  e.currentTarget.setAttribute("aria-label", showing ? "Hide password" : "Show password");
});

document.getElementById("form-login").addEventListener("submit", async (event) => {
  event.preventDefault();
  const submitBtn = event.target.querySelector('button[type="submit"]');
  const raw = Object.fromEntries(new FormData(event.target).entries());
  await withBusy(submitBtn, "Signing in...", async () => {
    try {
      await api("/api/auth/login", { method: "POST", body: JSON.stringify(raw) });
      event.target.reset();
      showToast("Signed in.");
      await initSession();
    } catch (err) {
      showToast(err.message, "error");
    }
  });
});

document.getElementById("logout-btn").addEventListener("click", async () => {
  await api("/api/auth/logout", { method: "POST" }).catch(() => {});
  claimsReqToken += 1;
  reportReqToken += 1;
  bugsReqToken += 1;
  closeClaimModal();
  closeBugModal();
  closePasswordModal();
  closeResetPasswordModal();
  closeInstallModal();
  closeLightbox();
  closeConfirm(false);

  state.user = null;
  state.claimFilter = "pending";
  state.bugFilter = "open";
  state.claimSearch = "";
  state.claimGeoFilter = "";
  state.dirSearch = "";
  state.repReqFilter = "all";
  state.reqSearch = "";
  state.traSearch = "";
  state.locations = [];
  state.medicines = [];
  state.doctors = [];
  state.representatives = [];
  state.transactions = [];
  state.requirements = [];
  state.users = [];
  state.claims = [];
  state.bugReports = [];
  state.repRequirements = [];
  state.repClaims = [];
  state.repReport = null;

  for (const id of [
    "search-claims",
    "search-directory",
    "search-requirements",
    "search-transactions",
    "filter-claims-geo",
  ]) {
    const el = document.getElementById(id);
    if (el) el.value = "";
  }
  for (const id of [
    "manager-claims-list",
    "table-requirements",
    "table-transactions",
    "report-content",
    "rep-requirements-list",
    "rep-claims-list",
    "rep-report-content",
    "rep-quick-summary",
    "admin-bugs-list",
    "list-locations",
    "list-medicines",
    "list-doctors",
    "list-representatives",
    "list-users",
  ]) {
    const el = document.getElementById(id);
    if (el) el.innerHTML = "";
  }
  for (const pillId of ["pending-count-pill", "open-bugs-pill", "rep-offline-queue-bar"]) {
    document.getElementById(pillId)?.classList.add("hidden");
  }
  showShell("login");
  showToast("Signed out.");
});

document.getElementById("req-rep-select").addEventListener("change", () =>
  syncDoctorSelectForRep("req-rep-select", "req-doc-select")
);
document.getElementById("tra-rep-select").addEventListener("change", () =>
  syncDoctorSelectForRep("tra-rep-select", "tra-doc-select")
);

document.getElementById("search-claims").addEventListener("input", (e) => {
  state.claimSearch = e.target.value;
  renderManagerClaims();
});

document.getElementById("filter-claims-geo").addEventListener("change", (e) => {
  state.claimGeoFilter = e.target.value;
  renderManagerClaims();
});

document.getElementById("search-directory").addEventListener("input", (e) => {
  state.dirSearch = e.target.value;
  renderManagerDirectory();
});

document.getElementById("rep-req-segmented").addEventListener("click", (event) => {
  const btn = event.target.closest(".seg-btn");
  if (!btn) return;
  document.querySelectorAll("#rep-req-segmented .seg-btn").forEach((b) => {
    b.classList.remove("active");
    b.setAttribute("aria-pressed", "false");
  });
  btn.classList.add("active");
  btn.setAttribute("aria-pressed", "true");
  state.repReqFilter = btn.dataset.filter;
  renderRepRequirements();
});

function bindCollapsible(toggleId, cardId) {
  const btn = document.getElementById(toggleId);
  const card = document.getElementById(cardId);
  if (!btn || !card) return;
  btn.addEventListener("click", () => {
    const isHidden = card.classList.toggle("hidden");
    btn.setAttribute("aria-expanded", String(!isHidden));
  });
}

bindCollapsible("toggle-req-form", "req-form-card");
bindCollapsible("toggle-tra-form", "tra-form-card");

document.getElementById("search-requirements").addEventListener("input", (e) => {
  state.reqSearch = e.target.value;
  renderDeliveryTable("table-requirements", "req-total-count", state.requirements, "requirements", state.reqSearch);
});

document.getElementById("search-transactions").addEventListener("input", (e) => {
  state.traSearch = e.target.value;
  renderDeliveryTable("table-transactions", "tra-total-count", state.transactions, "transactions", state.traSearch);
});

document.getElementById("refresh-claims-btn").addEventListener("click", (e) =>
  withBusy(e.currentTarget, "Refreshing...", () =>
    loadManagerClaims().catch((err) => showToast(err.message, "error"))
  )
);
document.getElementById("report-rep-select").addEventListener("change", () =>
  loadManagerReport().catch((err) => showToast(err.message, "error"))
);
document.getElementById("report-date-from").addEventListener("change", () =>
  loadManagerReport().catch((err) => showToast(err.message, "error"))
);
document.getElementById("report-date-to").addEventListener("change", () =>
  loadManagerReport().catch((err) => showToast(err.message, "error"))
);
document.getElementById("clear-report-dates-btn").addEventListener("click", () => {
  document.getElementById("report-date-from").value = "";
  document.getElementById("report-date-to").value = "";
  loadManagerReport().catch((err) => showToast(err.message, "error"));
});
document.getElementById("export-report-csv-btn").addEventListener("click", () => {
  const repId = document.getElementById("report-rep-select").value;
  if (!repId) {
    showToast("Select a representative first.", "error");
    return;
  }
  try {
    const qs = buildDateRangeQuery("report-date-from", "report-date-to");
    window.location.href = `/api/reports/${repId}/export.csv${qs}`;
  } catch (err) {
    showToast(err.message, "error");
  }
});
document.getElementById("refresh-report-btn").addEventListener("click", (e) =>
  withBusy(e.currentTarget, "Refreshing...", () =>
    loadManagerReport().catch((err) => showToast(err.message, "error"))
  )
);
document.getElementById("rep-report-date-from").addEventListener("change", () =>
  loadRepReport().catch((err) => showToast(err.message, "error"))
);
document.getElementById("rep-report-date-to").addEventListener("change", () =>
  loadRepReport().catch((err) => showToast(err.message, "error"))
);
document.getElementById("clear-rep-report-dates-btn").addEventListener("click", () => {
  document.getElementById("rep-report-date-from").value = "";
  document.getElementById("rep-report-date-to").value = "";
  loadRepReport().catch((err) => showToast(err.message, "error"));
});
document.getElementById("sync-offline-claims-btn")?.addEventListener("click", (e) =>
  withBusy(e.currentTarget, "Syncing...", async () => {
    if (!navigator.onLine) {
      showToast("Still offline — saved proofs will sync automatically when connected.", "error");
      return;
    }
    await syncOfflineClaims();
  }).catch((err) => showToast(err.message, "error"))
);
document.getElementById("refresh-rep-btn").addEventListener("click", (e) =>
  withBusy(e.currentTarget, "Refreshing...", () =>
    refreshRep().catch((err) => showToast(err.message, "error"))
  )
);

document.getElementById("user-role-select").addEventListener("change", (e) => {
  document.getElementById("user-rep-wrap").classList.toggle("hidden", e.target.value !== "rep");
});

// Modal & Dropzone wiring
document.getElementById("close-claim-modal").addEventListener("click", closeClaimModal);
document.getElementById("cancel-claim-modal").addEventListener("click", closeClaimModal);
document.getElementById("capture-geo-btn").addEventListener("click", captureDeviceLocation);
document.getElementById("close-lightbox").addEventListener("click", closeLightbox);
document.getElementById("lightbox-modal").addEventListener("click", (e) => {
  if (e.target.id === "lightbox-modal") closeLightbox();
});
document.getElementById("confirm-cancel").addEventListener("click", () => closeConfirm(false));
document.getElementById("confirm-ok").addEventListener("click", () => closeConfirm(true));

const dropzone = document.getElementById("proof-dropzone");
const fileInput = document.getElementById("claim-proof-file");

fileInput.addEventListener("change", () => updateDropzonePreview(fileInput.files[0]));
dropzone.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropzone.classList.add("dragover");
});
dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
dropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropzone.classList.remove("dragover");
  if (e.dataTransfer.files.length) {
    fileInput.files = e.dataTransfer.files;
    updateDropzonePreview(e.dataTransfer.files[0]);
  }
});

document.getElementById("form-claim").addEventListener("submit", async (event) => {
  event.preventDefault();
  const submitBtn = event.target.querySelector('button[type="submit"]');
  const selectedItems = Array.from(document.querySelectorAll("#claim-visit-items .claim-visit-row"))
    .filter((row) => row.querySelector(".claim-item-check")?.checked)
    .map((row) => ({
      requirement_id: Number(row.dataset.reqId),
      sample_count: Number(row.querySelector(".claim-item-count").value),
    }));

  if (!selectedItems.length) {
    showToast("Select at least one medicine for this visit.", "error");
    return;
  }

  const formData = new FormData(event.target);
  formData.set("items_json", JSON.stringify(selectedItems));
  for (const key of ["latitude", "longitude", "location_accuracy_m"]) {
    if (!formData.get(key)) formData.delete(key);
  }

  await withBusy(submitBtn, "Uploading...", async () => {
    const rawProof = document.getElementById("claim-proof-file").files?.[0];
    const proofToSend =
      rawProof && window.RepOffline
        ? await window.RepOffline.compressImageIfNeeded(rawProof)
        : rawProof;
    if (proofToSend) {
      formData.set("proof", proofToSend);
    }

    const queuePayload = async () => {
      if (!window.RepOffline || !proofToSend) return false;
      const latRaw = formData.get("latitude");
      const lonRaw = formData.get("longitude");
      const accRaw = formData.get("location_accuracy_m");
      try {
        await window.RepOffline.enqueueClaim(
          {
            rep_id: state.user?.rep_id ?? null,
            items_json: formData.get("items_json"),
            delivery_date: formData.get("delivery_date"),
            notes: formData.get("notes") || "",
            latitude: latRaw ? Number(latRaw) : null,
            longitude: lonRaw ? Number(lonRaw) : null,
            location_accuracy_m: accRaw ? Number(accRaw) : null,
          },
          proofToSend
        );
      } catch (queueErr) {
        showToast(queueErr.message || "Could not save proof offline on this device.", "error");
        return false;
      }
      closeClaimModal();
      await updateOfflineQueueBanner();
      showToast("Connection unavailable — saved offline and will sync automatically when online.");
      return true;
    };

    if (!navigator.onLine && (await queuePayload())) {
      return;
    }

    try {
      const created = await api("/api/rep/claims/batch", { method: "POST", body: formData });
      closeClaimModal();
      showToast(
        `Submitted delivery proof for ${created.length} medicine${created.length === 1 ? "" : "s"}.`
      );
      await refreshRep();
    } catch (err) {
      const canQueueLocally = err.isNetworkError || err.status === 429 || (err.status ?? 0) >= 500;
      if (canQueueLocally && (await queuePayload())) {
        return;
      }
      showToast(err.message, "error");
    }
  });
});

function bindManagerForm(formId, endpoint, transform) {
  document.getElementById(formId).addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.target;
    const submitBtn = form.querySelector('button[type="submit"]');
    const raw = Object.fromEntries(new FormData(form).entries());
    await withBusy(submitBtn, "Saving...", async () => {
      try {
        await api(endpoint, { method: "POST", body: JSON.stringify(transform(raw)) });
        form.reset();
        if (formId === "form-user") {
          const roleEl = document.getElementById("user-role-select");
          document.getElementById("user-rep-wrap").classList.toggle("hidden", roleEl.value !== "rep");
        }
        showToast("Saved.");
        await refreshManager();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

bindManagerForm("form-location", "/api/locations", (d) => ({
  name: d.name,
  latitude: d.latitude ? Number(d.latitude) : null,
  longitude: d.longitude ? Number(d.longitude) : null,
  radius_km: d.radius_km ? Number(d.radius_km) : 25.0,
}));
bindManagerForm("form-medicine", "/api/medicines", (d) => ({ name: d.name }));
bindManagerForm("form-doctor", "/api/doctors", (d) => ({
  name: d.name,
  location_id: Number(d.location_id),
  latitude: d.latitude ? Number(d.latitude) : null,
  longitude: d.longitude ? Number(d.longitude) : null,
}));
bindManagerForm("form-representative", "/api/representatives", (d) => ({
  name: d.name,
  location_id: Number(d.location_id),
  email: d.email || null,
  password: d.password || null,
}));
bindManagerForm("form-user", "/api/users", (d) => ({
  email: d.email,
  password: d.password,
  role: d.role,
  rep_id: d.role === "rep" && d.rep_id ? Number(d.rep_id) : null,
}));
function bindBatchMedicineForm({
  addBtnId,
  containerId,
  formId,
  warningId,
  repSelectId,
  docSelectId,
  dateInputId,
  endpoint,
  successVerb,
}) {
  document.getElementById(addBtnId).addEventListener("click", () => {
    const container = document.getElementById(containerId);
    const usedIds = new Set(
      Array.from(container.querySelectorAll(".med-select-item")).map((s) => Number(s.value))
    );
    const nextMed = state.medicines.find((m) => !usedIds.has(m.id));
    container.appendChild(buildMedicineRow(containerId, nextMed ? nextMed.id : "", 10));
    updateMedRowRemoveButtons(containerId);
  });

  document.getElementById(formId).addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.target;
    const submitBtn = form.querySelector('button[type="submit"]');
    const warnEl = document.getElementById(warningId);
    warnEl.classList.add("hidden");
    warnEl.textContent = "";

    const repId = Number(document.getElementById(repSelectId).value);
    const doctorId = Number(document.getElementById(docSelectId).value);
    const entryDate = document.getElementById(dateInputId).value;
    const rows = Array.from(document.querySelectorAll(`#${containerId} .med-row`));
    const items = rows.map((row) => ({
      medicine_id: Number(row.querySelector(".med-select-item").value),
      sample_count: Number(row.querySelector(".med-count-item").value),
    }));

    const seenMeds = new Set();
    for (const item of items) {
      if (seenMeds.has(item.medicine_id)) {
        const msg = "Each medicine can only be added once per doctor visit.";
        warnEl.textContent = msg;
        warnEl.classList.remove("hidden");
        showToast(msg, "error");
        return;
      }
      seenMeds.add(item.medicine_id);
    }

    await withBusy(submitBtn, "Saving...", async () => {
      try {
        const created = await api(endpoint, {
          method: "POST",
          body: JSON.stringify({
            rep_id: repId,
            doctor_id: doctorId,
            date: entryDate,
            items,
          }),
        });
        form.reset();
        const container = document.getElementById(containerId);
        container.innerHTML = "";
        container.appendChild(buildMedicineRow(containerId, "", 10));
        updateMedRowRemoveButtons(containerId);
        showToast(`${successVerb} ${created.length} medicine${created.length === 1 ? "" : "s"}.`);
        await refreshManager();
      } catch (err) {
        warnEl.textContent = err.message;
        warnEl.classList.remove("hidden");
        showToast(err.message, "error");
      }
    });
  });
}

bindBatchMedicineForm({
  addBtnId: "add-req-med-row",
  containerId: "req-medicine-rows",
  formId: "form-requirement",
  warningId: "req-conflict-warning",
  repSelectId: "req-rep-select",
  docSelectId: "req-doc-select",
  dateInputId: "req-date",
  endpoint: "/api/requirements/batch",
  successVerb: "Assigned",
});

bindBatchMedicineForm({
  addBtnId: "add-tra-med-row",
  containerId: "tra-medicine-rows",
  formId: "form-transaction",
  warningId: "tra-form-warning",
  repSelectId: "tra-rep-select",
  docSelectId: "tra-doc-select",
  dateInputId: "tra-date",
  endpoint: "/api/transactions/batch",
  successVerb: "Recorded",
});

// --- Bug Report Modal ---

function detectDeviceSummary() {
  const ua = navigator.userAgent || "Unknown browser";
  let os = "Unknown OS";
  if (/Android/i.test(ua)) os = "Android";
  else if (/iPhone|iPad|iPod/i.test(ua)) os = "iOS";
  else if (/Windows/i.test(ua)) os = "Windows";
  else if (/Mac OS X/i.test(ua)) os = "macOS";
  else if (/Linux/i.test(ua)) os = "Linux";

  let browser = "Browser";
  if (/Edg\//i.test(ua)) browser = "Edge";
  else if (/Chrome\//i.test(ua)) browser = "Chrome";
  else if (/Firefox\//i.test(ua)) browser = "Firefox";
  else if (/Safari\//i.test(ua)) browser = "Safari";

  return `${os} ${browser} (${window.innerWidth}x${window.innerHeight})`;
}

function openBugModal(event) {
  const isStandalone =
    window.matchMedia("(display-mode: standalone)").matches || Boolean(window.navigator.standalone);
  document.getElementById("bug-surface").value = isStandalone ? "app" : "website";
  document.getElementById("bug-device").value = detectDeviceSummary();
  document.getElementById("bug-description").value = "";
  document.getElementById("bug-attachment").value = "";
  openModalDialog(
    document.getElementById("bug-modal"),
    document.getElementById("bug-description"),
    event?.currentTarget || document.getElementById("open-bug-modal-btn")
  );
}

function closeBugModal() {
  closeModalDialog(document.getElementById("bug-modal"));
}

document.getElementById("open-bug-modal-btn").addEventListener("click", openBugModal);
document.getElementById("close-bug-modal").addEventListener("click", closeBugModal);
document.getElementById("cancel-bug-modal").addEventListener("click", closeBugModal);
document.getElementById("bug-modal").addEventListener("click", (e) => {
  if (e.target.id === "bug-modal") closeBugModal();
});

document.getElementById("bugs-segmented").addEventListener("click", (event) => {
  const btn = event.target.closest(".seg-btn");
  if (!btn) return;
  document.querySelectorAll("#bugs-segmented .seg-btn").forEach((b) => {
    b.classList.remove("active");
    b.setAttribute("aria-pressed", "false");
  });
  btn.classList.add("active");
  btn.setAttribute("aria-pressed", "true");
  state.bugFilter = btn.dataset.status;
  loadBugReports().catch((err) => showToast(err.message, "error"));
});

document.getElementById("refresh-bugs-btn").addEventListener("click", (e) =>
  withBusy(e.currentTarget, "Refreshing...", () =>
    loadBugReports().catch((err) => showToast(err.message, "error"))
  )
);

document.getElementById("form-bug").addEventListener("submit", async (event) => {
  event.preventDefault();
  const submitBtn = event.target.querySelector('button[type="submit"]');
  const formData = new FormData(event.target);
  const fileInputEl = document.getElementById("bug-attachment");
  if (!fileInputEl.files || fileInputEl.files.length === 0) {
    formData.delete("attachment");
  } else if (window.RepOffline) {
    const compressed = await window.RepOffline.compressImageIfNeeded(fileInputEl.files[0]);
    formData.set("attachment", compressed);
  }
  await withBusy(submitBtn, "Sending...", async () => {
    try {
      await api("/api/bug-reports", { method: "POST", body: formData });
      closeBugModal();
      showToast("Bug report sent. Thank you!");
      if (state.user && state.user.role === "admin") {
        await loadBugReports();
      }
    } catch (err) {
      showToast(err.message, "error");
    }
  });
});

// --- Change Password Modal ---

function openPasswordModal(event) {
  document.getElementById("form-change-password").reset();
  openModalDialog(
    document.getElementById("password-modal"),
    document.getElementById("pw-current"),
    event?.currentTarget || document.getElementById("open-password-modal-btn")
  );
}

function closePasswordModal() {
  closeModalDialog(document.getElementById("password-modal"));
}

document.getElementById("open-password-modal-btn").addEventListener("click", openPasswordModal);
document.getElementById("close-password-modal").addEventListener("click", closePasswordModal);
document.getElementById("cancel-password-modal").addEventListener("click", closePasswordModal);
document.getElementById("password-modal").addEventListener("click", (e) => {
  if (e.target.id === "password-modal") closePasswordModal();
});

document.getElementById("form-change-password").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  const submitBtn = form.querySelector('button[type="submit"]');
  const current_password = document.getElementById("pw-current").value;
  const new_password = document.getElementById("pw-new").value;
  const confirm_password = document.getElementById("pw-confirm").value;

  if (new_password !== confirm_password) {
    showToast("New password and confirmation do not match.", "error");
    return;
  }

  await withBusy(submitBtn, "Updating...", async () => {
    try {
      await api("/api/auth/change-password", {
        method: "POST",
        body: JSON.stringify({ current_password, new_password }),
      });
      form.reset();
      closePasswordModal();
      showToast("Password updated successfully.");
    } catch (err) {
      showToast(err.message, "error");
    }
  });
});

// --- Admin: Reset User Password Modal ---

function openResetPasswordModal(userId, emailLabel, triggerEl = null) {
  document.getElementById("form-admin-reset-password").reset();
  document.getElementById("admin-reset-user-id").value = String(userId);
  document.getElementById("admin-reset-target-label").textContent =
    `Set a temporary password for ${emailLabel}. Existing sessions for this account will be signed out.`;
  openModalDialog(
    document.getElementById("reset-password-modal"),
    document.getElementById("admin-reset-new-pw"),
    triggerEl
  );
}

function closeResetPasswordModal() {
  closeModalDialog(document.getElementById("reset-password-modal"));
}

document.getElementById("close-reset-password-modal").addEventListener("click", closeResetPasswordModal);
document.getElementById("cancel-reset-password-modal").addEventListener("click", closeResetPasswordModal);
document.getElementById("reset-password-modal").addEventListener("click", (e) => {
  if (e.target.id === "reset-password-modal") closeResetPasswordModal();
});

document.getElementById("form-admin-reset-password").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  const submitBtn = form.querySelector('button[type="submit"]');
  const userId = document.getElementById("admin-reset-user-id").value;
  const new_password = document.getElementById("admin-reset-new-pw").value;
  await withBusy(submitBtn, "Resetting...", async () => {
    try {
      await api(`/api/users/${userId}/reset-password`, {
        method: "POST",
        body: JSON.stringify({ new_password }),
      });
      form.reset();
      closeResetPasswordModal();
      showToast("User password reset.");
    } catch (err) {
      showToast(err.message, "error");
    }
  });
});

// --- PWA Installation & Service Worker ---

let deferredInstallPrompt = null;
const installBtn = document.getElementById("install-app-btn");
const loginInstallBtn = document.getElementById("login-install-btn");

function isRunningStandalone() {
  return (
    window.matchMedia("(display-mode: standalone)").matches || Boolean(window.navigator.standalone)
  );
}

function syncInstallButtons() {
  const show = !isRunningStandalone();
  if (installBtn) installBtn.classList.toggle("hidden", !show);
  if (loginInstallBtn) loginInstallBtn.classList.toggle("hidden", !show);
}

function openInstallModal(triggerEl = null) {
  const stepsEl = document.getElementById("install-modal-steps");
  const ua = navigator.userAgent || "";
  const isIOS = /iPhone|iPad|iPod/i.test(ua);
  const isAndroid = /Android/i.test(ua);

  if (isIOS) {
    stepsEl.innerHTML = `<p>Install <strong>RepresentativeChecker</strong> as a standalone iOS Web App:</p>
      <ol>
        <li>Open this URL in <strong>Safari</strong>.</li>
        <li>Tap the <strong>Share</strong> icon (square with upward arrow).</li>
        <li>Tap <strong>Add to Home Screen</strong>, verify <em>Open as Web App</em> is enabled, and tap <strong>Add</strong>.</li>
      </ol>`;
  } else if (isAndroid) {
    stepsEl.innerHTML = `<p>Install <strong>RepresentativeChecker</strong> as a standalone Android Web App (not just a bookmark):</p>
      <ol>
        <li>Open this URL in <strong>Google Chrome</strong> over HTTPS.</li>
        <li>Tap Chrome menu <strong>⋮ → Install app</strong> (or accept the <strong>Install RepChecker</strong> prompt).</li>
        <li>Note: If Chrome only shows <em>Add to Home screen</em>, the browser is waiting for a trusted HTTPS certificate or a brief engagement check.</li>
      </ol>`;
  } else {
    stepsEl.innerHTML = `<p>Install <strong>RepresentativeChecker</strong> as a standalone desktop Web App:</p>
      <ol>
        <li>Open in a Chromium browser (<strong>Chrome, Edge, or Brave</strong>) over trusted HTTPS.</li>
        <li>Click the <strong>Install</strong> icon in the address bar, or open menu <strong>⋮ → Cast, save, and share → Install RepresentativeChecker</strong>.</li>
      </ol>`;
  }

  openModalDialog(
    document.getElementById("install-modal"),
    document.getElementById("done-install-modal"),
    triggerEl
  );
}

function closeInstallModal() {
  closeModalDialog(document.getElementById("install-modal"));
}

document.getElementById("close-install-modal")?.addEventListener("click", closeInstallModal);
document.getElementById("done-install-modal")?.addEventListener("click", closeInstallModal);
document.getElementById("install-modal")?.addEventListener("click", (e) => {
  if (e.target.id === "install-modal") closeInstallModal();
});

async function handleInstallClick(event) {
  if (deferredInstallPrompt) {
    deferredInstallPrompt.prompt();
    const { outcome } = await deferredInstallPrompt.userChoice;
    deferredInstallPrompt = null;
    if (outcome === "accepted") {
      if (installBtn) installBtn.classList.add("hidden");
      if (loginInstallBtn) loginInstallBtn.classList.add("hidden");
      showToast("RepChecker installed on your device.");
    }
    return;
  }
  openInstallModal(event.currentTarget);
}

window.addEventListener("beforeinstallprompt", (event) => {
  event.preventDefault();
  deferredInstallPrompt = event;
  syncInstallButtons();
});

installBtn?.addEventListener("click", handleInstallClick);
loginInstallBtn?.addEventListener("click", handleInstallClick);

window.addEventListener("appinstalled", () => {
  deferredInstallPrompt = null;
  closeInstallModal();
  if (installBtn) installBtn.classList.add("hidden");
  if (loginInstallBtn) loginInstallBtn.classList.add("hidden");
});

syncInstallButtons();

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  });
}

// --- Network & Server Connectivity Monitoring ---

window.addEventListener("offline", () => {
  healthCheckToken += 1;
  setConnectionStatus(CONNECTION_STATUS.OFFLINE);
});

window.addEventListener("online", async () => {
  const ok = await checkServerHealth();
  if (!ok) return;
  try {
    if (!state.user) {
      await initSession();
    } else if (state.user.role === "rep") {
      await syncOfflineClaims();
    }
  } catch {
    // Connectivity errors are already surfaced via banner/toasts
  }
});

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") {
    checkServerHealth();
  }
});

const connectionRetryBtn = document.getElementById("connection-retry-btn");
if (connectionRetryBtn) {
  connectionRetryBtn.addEventListener("click", (e) =>
    withBusy(e.currentTarget, "Checking...", async () => {
      const ok = await checkServerHealth();
      if (!ok) return;
      try {
        if (!state.user) {
          await initSession();
        } else if (state.user.role === "admin" || state.user.role === "manager") {
          await refreshManager();
        } else {
          await syncOfflineClaims();
          await refreshRep();
        }
      } catch (err) {
        showToast(err.message || "Could not refresh workspace.", "error");
      }
    })
  );
}

if (!navigator.onLine) {
  setConnectionStatus(CONNECTION_STATUS.OFFLINE);
}
scheduleHealthPoll();

initSession();
