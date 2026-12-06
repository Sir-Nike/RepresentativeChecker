const state = {
  user: null,
  claimFilter: "pending",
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
  repRequirements: [],
  repClaims: [],
  repReport: null,
};

let confirmResolver = null;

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

  const response = await fetch(path, {
    credentials: "same-origin",
    headers,
    ...options,
  });
  if (response.status === 204) return null;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.detail || `Request failed (${response.status})`);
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
  return `<span class="pill ${cls}">${label}</span>`;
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

// --- Confirm & Lightbox Modals ---

function confirmAction(title, message) {
  document.getElementById("confirm-title").textContent = title;
  document.getElementById("confirm-message").textContent = message;
  document.getElementById("confirm-modal").classList.remove("hidden");
  return new Promise((resolve) => {
    confirmResolver = resolve;
  });
}

function closeConfirm(result) {
  document.getElementById("confirm-modal").classList.add("hidden");
  if (confirmResolver) {
    const resolve = confirmResolver;
    confirmResolver = null;
    resolve(result);
  }
}

function openLightbox(url, title) {
  document.getElementById("lightbox-title").textContent = title || "Proof Preview";
  document.getElementById("lightbox-img").src = url;
  document.getElementById("lightbox-open-tab").href = url;
  document.getElementById("lightbox-modal").classList.remove("hidden");
}

function closeLightbox() {
  document.getElementById("lightbox-modal").classList.add("hidden");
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
        <h3>Dr. ${escapeHtml(doc.doctor)}</h3>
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
      <img src="${escapeHtml(claim.proof_url)}" alt="Proof ${escapeHtml(claim.code)}" data-action="lightbox" data-url="${escapeHtml(claim.proof_url)}" data-title="${escapeHtml(claim.code)} — ${escapeHtml(claim.proof_original_name)}" />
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
  document.getElementById("loc-count").textContent = String(state.locations.length);
  document.getElementById("med-count").textContent = String(state.medicines.length);
  document.getElementById("doc-count").textContent = String(state.doctors.length);
  document.getElementById("rep-count").textContent = String(state.representatives.length);
  document.getElementById("user-count").textContent = String(state.users.length);

  document.getElementById("list-locations").innerHTML = state.locations.length
    ? state.locations
        .map(
          (l) => `<li>
            <span class="entity-primary"><span class="code-badge">${escapeHtml(l.code)}</span>${escapeHtml(l.name)}</span>
            <button class="btn btn-danger-ghost" data-action="delete" data-resource="locations" data-id="${l.id}" data-label="${escapeHtml(l.name)}">Delete</button>
          </li>`
        )
        .join("")
    : `<li class="muted">No territories added yet.</li>`;

  document.getElementById("list-medicines").innerHTML = state.medicines.length
    ? state.medicines
        .map(
          (m) => `<li>
            <span class="entity-primary"><span class="code-badge">${escapeHtml(m.code)}</span>${escapeHtml(m.name)}</span>
            <button class="btn btn-danger-ghost" data-action="delete" data-resource="medicines" data-id="${m.id}" data-label="${escapeHtml(m.name)}">Delete</button>
          </li>`
        )
        .join("")
    : `<li class="muted">No medicines added yet.</li>`;

  document.getElementById("list-doctors").innerHTML = state.doctors.length
    ? state.doctors
        .map(
          (d) => `<li>
            <span class="entity-primary"><span class="code-badge">${escapeHtml(d.code)}</span>Dr. ${escapeHtml(d.name)} <span class="muted">${escapeHtml(d.location_name)}</span></span>
            <button class="btn btn-danger-ghost" data-action="delete" data-resource="doctors" data-id="${d.id}" data-label="Dr. ${escapeHtml(d.name)}">Delete</button>
          </li>`
        )
        .join("")
    : `<li class="muted">No doctors added yet.</li>`;

  document.getElementById("list-representatives").innerHTML = state.representatives.length
    ? state.representatives
        .map(
          (r) => `<li>
            <span class="entity-primary">
              <span class="code-badge">${escapeHtml(r.code)}</span>
              <strong>${escapeHtml(r.name)}</strong>
              <span class="muted">${escapeHtml(r.location_name)}</span>
              ${r.username ? `<span class="pill pill-info">@${escapeHtml(r.username)}</span>` : `<span class="pill pill-neutral">No login</span>`}
            </span>
            <button class="btn btn-danger-ghost" data-action="delete" data-resource="representatives" data-id="${r.id}" data-label="${escapeHtml(r.name)}">Delete</button>
          </li>`
        )
        .join("")
    : `<li class="muted">No representatives added yet.</li>`;

  document.getElementById("list-users").innerHTML = state.users
    .map(
      (u) => `<li>
        <span class="entity-primary">
          <strong>@${escapeHtml(u.username)}</strong>
          <span class="pill ${u.role === "manager" ? "pill-info" : "pill-neutral"}">${escapeHtml(u.role)}</span>
          ${u.rep_name ? `<span class="muted">Linked to ${escapeHtml(u.rep_name)}</span>` : ""}
        </span>
        ${
          u.id !== state.user.id
            ? `<button class="btn btn-danger-ghost" data-action="delete" data-resource="users" data-id="${u.id}" data-label="@${escapeHtml(u.username)}">Delete</button>`
            : `<span class="muted">Signed in</span>`
        }
      </li>`
    )
    .join("");

  populateSelect(document.getElementById("doc-loc-select"), state.locations, (l) => l.name, "Add a territory first");
  populateSelect(document.getElementById("rep-loc-select"), state.locations, (l) => l.name, "Add a territory first");
  populateSelect(document.getElementById("req-rep-select"), state.representatives, (r) => `${r.name} (${r.location_name})`, "Add a representative first");
  populateSelect(document.getElementById("tra-rep-select"), state.representatives, (r) => `${r.name} (${r.location_name})`, "Add a representative first");
  populateSelect(document.getElementById("req-med-select"), state.medicines, (m) => m.name, "Add a medicine first");
  populateSelect(document.getElementById("tra-med-select"), state.medicines, (m) => m.name, "Add a medicine first");
  populateSelect(document.getElementById("report-rep-select"), state.representatives, (r) => `${r.code} · ${r.name} (${r.location_name})`, "No representatives");
  populateSelect(
    document.getElementById("user-rep-select"),
    state.representatives.filter((r) => !r.username),
    (r) => `${r.code} · ${r.name}`,
    "All reps have accounts"
  );

  syncDoctorSelectForRep("req-rep-select", "req-doc-select");
  syncDoctorSelectForRep("tra-rep-select", "tra-doc-select");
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
        <td><span class="code-badge">${escapeHtml(row.code)}</span></td>
        <td><strong>${escapeHtml(row.rep_name)}</strong></td>
        <td>Dr. ${escapeHtml(row.doctor_name)}</td>
        <td>${escapeHtml(row.medicine_name)}</td>
        <td class="num">${row.sample_count}</td>
        <td>${escapeHtml(row.location_name)}</td>
        <td>${escapeHtml(row.date)}</td>
        <td class="num"><button class="btn btn-danger-ghost" data-action="delete" data-resource="${resource}" data-id="${row.id}" data-label="${escapeHtml(row.code)}">Delete</button></td>
      </tr>`
    )
    .join("");
}

function renderManagerClaims() {
  const container = document.getElementById("manager-claims-list");
  if (!state.claims.length) {
    container.innerHTML = `<div class="empty-state">No submissions in this view.</div>`;
    return;
  }

  container.innerHTML = state.claims
    .map((c) => {
      const hasDiff =
        c.sample_count !== c.required_sample_count || c.delivery_date !== c.required_date;

      const footerHtml =
        c.status === "pending"
          ? `<div class="review-bar">
              <input type="text" id="review-note-${c.id}" placeholder="Optional review note (or reason for rejection)" />
              <button class="btn btn-approve" data-action="review" data-id="${c.id}" data-decision="approved">Approve &amp; Log</button>
              <button class="btn btn-danger-ghost" data-action="review" data-id="${c.id}" data-decision="rejected">Reject</button>
            </div>`
          : `<div class="review-bar" style="justify-content:space-between">
              <span class="muted">
                Reviewed by <strong>@${escapeHtml(c.reviewed_by_username || "manager")}</strong>
                ${c.review_notes ? ` · "${escapeHtml(c.review_notes)}"` : ""}
              </span>
              ${c.transaction_code ? `<span class="code-badge">Logged ${escapeHtml(c.transaction_code)}</span>` : ""}
            </div>`;

      return `<div class="claim-card">
        <div class="claim-layout">
          <div>
            <div class="claim-top">
              <span class="code-badge">${escapeHtml(c.code)}</span>
              ${statusPill(c.status)}
              <span class="claim-heading">${escapeHtml(c.rep_name)} &rarr; Dr. ${escapeHtml(c.doctor_name)}</span>
              <span class="muted">(${escapeHtml(c.location_name)})</span>
            </div>

            <div class="diff-grid">
              <div class="diff-box">
                <div class="diff-label">Assigned Requirement · ${escapeHtml(c.requirement_code)}</div>
                <div><strong>${escapeHtml(c.medicine_name)}</strong></div>
                <div>${c.required_sample_count} samples · ${escapeHtml(c.required_date)}</div>
              </div>
              <div class="diff-box ${hasDiff ? "mismatch" : ""}">
                <div class="diff-label">Claimed Delivery ${hasDiff ? "· Differs from Requirement" : "· Exact Match"}</div>
                <div><strong>${escapeHtml(c.medicine_name)}</strong></div>
                <div>${c.sample_count} samples · ${escapeHtml(c.delivery_date)}</div>
              </div>
            </div>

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
  const query = state.claimFilter ? `?status=${encodeURIComponent(state.claimFilter)}` : "";
  const [filtered, pending] = await Promise.all([
    api(`/api/claims${query}`),
    api("/api/claims?status=pending"),
  ]);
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

async function loadManagerReport() {
  const container = document.getElementById("report-content");
  const repId = document.getElementById("report-rep-select").value;
  if (!repId) {
    container.innerHTML = `<div class="empty-state">Add a representative in Directory &amp; Access to view compliance reports.</div>`;
    return;
  }
  const report = await api(`/api/reports/${repId}`);
  container.innerHTML = renderReportHtml(report);
}

async function refreshManager() {
  const [locations, medicines, doctors, representatives, transactions, requirements, users] =
    await Promise.all([
      api("/api/locations"),
      api("/api/medicines"),
      api("/api/doctors"),
      api("/api/representatives"),
      api("/api/transactions"),
      api("/api/requirements"),
      api("/api/users"),
    ]);
  Object.assign(state, { locations, medicines, doctors, representatives, transactions, requirements, users });
  renderManagerDirectory();
  renderDeliveryTable("table-requirements", "req-total-count", state.requirements, "requirements", state.reqSearch);
  renderDeliveryTable("table-transactions", "tra-total-count", state.transactions, "transactions", state.traSearch);
  await Promise.all([loadManagerClaims(), loadManagerReport()]);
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
  if (!state.repRequirements.length) {
    container.innerHTML = `<div class="empty-state">No requirements assigned to you yet.</div>`;
    return;
  }

  container.innerHTML = `<div class="table-wrap"><table>
    <thead>
      <tr>
        <th>Code</th>
        <th>Doctor</th>
        <th>Medicine</th>
        <th class="num">Samples</th>
        <th>Required Date</th>
        <th>Status</th>
        <th></th>
      </tr>
    </thead>
    <tbody>
      ${state.repRequirements
        .map((req) => {
          const canSubmit = req.claim_status === "unclaimed" || req.claim_status === "rejected";
          const noteHtml =
            req.claim_status === "rejected" && req.latest_review_notes
              ? `<div class="callout callout-bad">Rejected: ${escapeHtml(req.latest_review_notes)}</div>`
              : "";
          return `<tr>
            <td><span class="code-badge">${escapeHtml(req.code)}</span></td>
            <td><strong>Dr. ${escapeHtml(req.doctor_name)}</strong><div class="muted" style="font-size:12px">${escapeHtml(req.location_name)}</div></td>
            <td>${escapeHtml(req.medicine_name)}</td>
            <td class="num">${req.sample_count}</td>
            <td>${escapeHtml(req.date)}</td>
            <td>${statusPill(req.claim_status)}${noteHtml}</td>
            <td class="num">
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
              <span class="claim-heading">Dr. ${escapeHtml(c.doctor_name)} · ${escapeHtml(c.medicine_name)}</span>
            </div>
            <div class="diff-grid">
              <div class="diff-box">
                <div class="diff-label">Requirement · ${escapeHtml(c.requirement_code)}</div>
                <div>${c.required_sample_count} samples · ${escapeHtml(c.required_date)}</div>
              </div>
              <div class="diff-box">
                <div class="diff-label">Your Claim</div>
                <div>${c.sample_count} samples · ${escapeHtml(c.delivery_date)}</div>
              </div>
            </div>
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

async function refreshRep() {
  const [repRequirements, repClaims, report] = await Promise.all([
    api("/api/rep/requirements"),
    api("/api/rep/claims"),
    api(`/api/reports/${state.user.rep_id}`),
  ]);
  state.repRequirements = repRequirements;
  state.repClaims = repClaims;
  state.repReport = report;
  renderRepSummary();
  renderRepRequirements();
  renderRepClaims();
  document.getElementById("rep-report-content").innerHTML = renderReportHtml(report);
}

// --- Claim Modal & Dropzone ---

function resetDropzone() {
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
  placeholder.classList.add("hidden");
  preview.classList.remove("hidden");

  if (file.type.startsWith("image/")) {
    const objectUrl = URL.createObjectURL(file);
    preview.innerHTML = `<img src="${objectUrl}" alt="Selected proof" /><div class="proof-filename">${escapeHtml(file.name)} (${Math.round(file.size / 1024)} KB)</div>`;
  } else {
    preview.innerHTML = `<div style="font-weight:600">${escapeHtml(file.name)}</div><div class="dropzone-hint">${Math.round(file.size / 1024)} KB · PDF ready to upload</div>`;
  }
}

function openClaimModal(requirementId) {
  const req = state.repRequirements.find((r) => r.id === requirementId);
  if (!req) return;
  document.getElementById("claim-req-id").value = req.id;
  document.getElementById("claim-sample-count").value = req.sample_count;
  document.getElementById("claim-delivery-date").value = req.date;
  document.getElementById("claim-notes").value = "";
  resetDropzone();
  document.getElementById("claim-modal-summary").innerHTML =
    `<strong>${escapeHtml(req.code)}</strong> · Deliver <strong>${req.sample_count}</strong> samples of <strong>${escapeHtml(req.medicine_name)}</strong> to <strong>Dr. ${escapeHtml(req.doctor_name)}</strong> (${escapeHtml(req.location_name)}) by <strong>${escapeHtml(req.date)}</strong>.`;
  document.getElementById("claim-modal").classList.remove("hidden");
}

function closeClaimModal() {
  document.getElementById("claim-modal").classList.add("hidden");
  resetDropzone();
}

// --- Session & Shell ---

function showShell(mode) {
  document.getElementById("view-login").classList.toggle("hidden", mode !== "login");
  document.getElementById("view-app").classList.toggle("hidden", mode === "login");
  document.getElementById("nav-manager").classList.toggle("hidden", mode !== "manager");
  document.getElementById("workspace-manager").classList.toggle("hidden", mode !== "manager");
  document.getElementById("nav-rep").classList.toggle("hidden", mode !== "rep");
  document.getElementById("workspace-rep").classList.toggle("hidden", mode !== "rep");

  if (state.user) {
    const isManager = state.user.role === "manager";
    document.getElementById("sidebar-role-label").textContent = isManager ? "Manager Console" : "Rep Portal";
    document.getElementById("user-avatar").textContent = state.user.username.slice(0, 1).toUpperCase();
    document.getElementById("user-name").textContent = `@${state.user.username}`;
    document.getElementById("user-role").textContent = isManager ? "Manager" : state.user.rep_name;
  }
}

async function initSession() {
  try {
    state.user = await api("/api/auth/me");
    if (state.user.role === "manager") {
      showShell("manager");
      await refreshManager();
    } else {
      showShell("rep");
      await refreshRep();
    }
  } catch {
    state.user = null;
    showShell("login");
  }
}

// --- Event Listeners ---

document.addEventListener("click", async (event) => {
  const trigger = event.target.closest("[data-action]");
  if (!trigger) return;

  const action = trigger.dataset.action;

  if (action === "lightbox") {
    openLightbox(trigger.dataset.url, trigger.dataset.title);
    return;
  }

  if (action === "open-claim") {
    openClaimModal(Number(trigger.dataset.id));
    return;
  }

  if (action === "delete") {
    const resource = trigger.dataset.resource;
    const id = Number(trigger.dataset.id);
    const label = trigger.dataset.label || `#${id}`;
    const ok = await confirmAction(
      "Confirm Deletion",
      `Are you sure you want to delete "${label}"? This action cannot be undone.`
    );
    if (!ok) return;
    try {
      await api(`/api/${resource}/${id}`, { method: "DELETE" });
      showToast(`Deleted ${label}.`);
      await refreshManager();
    } catch (err) {
      showToast(err.message, "error");
    }
    return;
  }

  if (action === "review") {
    const claimId = Number(trigger.dataset.id);
    const decision = trigger.dataset.decision;
    const noteInput = document.getElementById(`review-note-${claimId}`);
    const review_notes = noteInput ? noteInput.value : "";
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
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    closeClaimModal();
    closeLightbox();
    closeConfirm(false);
  }
});

document.querySelectorAll(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => {
    const scope = btn.dataset.scope;
    document.querySelectorAll(`.nav-item[data-scope="${scope}"]`).forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(`.panel[data-scope="${scope}"]`).forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(`${scope}-tab-${btn.dataset.tab}`).classList.add("active");
  });
});

document.getElementById("claims-segmented").addEventListener("click", (event) => {
  const btn = event.target.closest(".seg-btn");
  if (!btn) return;
  document.querySelectorAll("#claims-segmented .seg-btn").forEach((b) => b.classList.remove("active"));
  btn.classList.add("active");
  state.claimFilter = btn.dataset.status;
  loadManagerClaims().catch((err) => showToast(err.message, "error"));
});

document.getElementById("toggle-password").addEventListener("click", () => {
  const input = document.getElementById("login-password");
  input.type = input.type === "password" ? "text" : "password";
});

document.getElementById("form-login").addEventListener("submit", async (event) => {
  event.preventDefault();
  const raw = Object.fromEntries(new FormData(event.target).entries());
  try {
    await api("/api/auth/login", { method: "POST", body: JSON.stringify(raw) });
    event.target.reset();
    showToast("Signed in.");
    await initSession();
  } catch (err) {
    showToast(err.message, "error");
  }
});

document.getElementById("logout-btn").addEventListener("click", async () => {
  await api("/api/auth/logout", { method: "POST" }).catch(() => {});
  state.user = null;
  showShell("login");
  showToast("Signed out.");
});

document.getElementById("req-rep-select").addEventListener("change", () =>
  syncDoctorSelectForRep("req-rep-select", "req-doc-select")
);
document.getElementById("tra-rep-select").addEventListener("change", () =>
  syncDoctorSelectForRep("tra-rep-select", "tra-doc-select")
);

document.getElementById("search-requirements").addEventListener("input", (e) => {
  state.reqSearch = e.target.value;
  renderDeliveryTable("table-requirements", "req-total-count", state.requirements, "requirements", state.reqSearch);
});

document.getElementById("search-transactions").addEventListener("input", (e) => {
  state.traSearch = e.target.value;
  renderDeliveryTable("table-transactions", "tra-total-count", state.transactions, "transactions", state.traSearch);
});

document.getElementById("refresh-claims-btn").addEventListener("click", () =>
  loadManagerClaims().catch((e) => showToast(e.message, "error"))
);
document.getElementById("report-rep-select").addEventListener("change", () =>
  loadManagerReport().catch((e) => showToast(e.message, "error"))
);
document.getElementById("refresh-report-btn").addEventListener("click", () =>
  loadManagerReport().catch((e) => showToast(e.message, "error"))
);
document.getElementById("refresh-rep-btn").addEventListener("click", () =>
  refreshRep().catch((e) => showToast(e.message, "error"))
);

document.getElementById("user-role-select").addEventListener("change", (e) => {
  document.getElementById("user-rep-wrap").classList.toggle("hidden", e.target.value !== "rep");
});

// Modal & Dropzone wiring
document.getElementById("close-claim-modal").addEventListener("click", closeClaimModal);
document.getElementById("cancel-claim-modal").addEventListener("click", closeClaimModal);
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
  const formData = new FormData(event.target);
  try {
    await api("/api/rep/claims", { method: "POST", body: formData });
    closeClaimModal();
    showToast("Proof submitted for manager verification.");
    await refreshRep();
  } catch (err) {
    showToast(err.message, "error");
  }
});

function bindManagerForm(formId, endpoint, transform) {
  document.getElementById(formId).addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.target;
    const raw = Object.fromEntries(new FormData(form).entries());
    try {
      await api(endpoint, { method: "POST", body: JSON.stringify(transform(raw)) });
      form.reset();
      showToast("Saved.");
      await refreshManager();
    } catch (err) {
      showToast(err.message, "error");
    }
  });
}

bindManagerForm("form-location", "/api/locations", (d) => ({ name: d.name }));
bindManagerForm("form-medicine", "/api/medicines", (d) => ({ name: d.name }));
bindManagerForm("form-doctor", "/api/doctors", (d) => ({ name: d.name, location_id: Number(d.location_id) }));
bindManagerForm("form-representative", "/api/representatives", (d) => ({
  name: d.name,
  location_id: Number(d.location_id),
  username: d.username || null,
  password: d.password || null,
}));
bindManagerForm("form-user", "/api/users", (d) => ({
  username: d.username,
  password: d.password,
  role: d.role,
  rep_id: d.role === "rep" ? Number(d.rep_id) : null,
}));
bindManagerForm("form-requirement", "/api/requirements", (d) => ({
  rep_id: Number(d.rep_id),
  doctor_id: Number(d.doctor_id),
  medicine_id: Number(d.medicine_id),
  sample_count: Number(d.sample_count),
  date: d.date,
}));
bindManagerForm("form-transaction", "/api/transactions", (d) => ({
  rep_id: Number(d.rep_id),
  doctor_id: Number(d.doctor_id),
  medicine_id: Number(d.medicine_id),
  sample_count: Number(d.sample_count),
  date: d.date,
}));

initSession();
