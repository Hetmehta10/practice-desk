let token = null,
  me = null,
  active = null,
  clients = [],
  docs = [],
  poller = null;
const $ = (s) => document.querySelector(s),
  esc = (s) =>
    String(s ?? "").replace(
      /[&<>"']/g,
      (c) =>
        ({
          "&": "&amp;",
          "<": "&lt;",
          ">": "&gt;",
          '"': "&quot;",
          "'": "&#39;",
        })[c],
    );
async function api(path, opts = {}) {
  let h = opts.headers || {};
  if (token) h.Authorization = "Bearer " + token;
  if (opts.body && !(opts.body instanceof FormData))
    h["Content-Type"] = "application/json";
  let r = await fetch(path, { ...opts, headers: h });
  let d = await r.json().catch(() => ({ detail: "Request failed" }));
  if (!r.ok) throw Error(d.detail || "Request failed");
  return d;
}
function toast(s) {
  let n = document.createElement("div");
  n.className = "toast";
  n.textContent = s;
  document.body.append(n);
  setTimeout(() => n.remove(), 2800);
}
$("#loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    let d = await api("/api/login", {
      method: "POST",
      body: JSON.stringify({
        email: $("#email").value,
        password: $("#password").value,
      }),
    });
    token = d.token;
    me = await api("/api/me");
    clients = await api("/api/clients");
    active = clients[0]?.id;
    render();
  } catch (e) {
    toast(e.message);
  }
});
function render() {
  clearInterval(poller);
  $("#app").innerHTML =
    `<header class="topbar"><div class="brandline"><span class="brand">P<span>D</span></span> Practice Desk <span class="firm">${esc(me.firm_name)}</span></div><div class="userline">${esc(me.email)} <button class="secondary small" id="logout">Sign out</button></div></header><div class="layout"><aside><div style="width:100%"><div class="side-label">YOUR WORKSPACES</div><div id="clientList"></div></div></aside><main><div class="heading"><div><h1 id="clientTitle">Client workspace</h1><div class="sub">Review source documents, processing status and cited answers.</div></div><span class="pill">Firm isolated · Client scoped</span></div><div class="grid"><section><div class="panel"><h2>Upload documents</h2><div class="drop"><strong>Drop a PDF or image into the workspace</strong><p>PDF, PNG or JPEG · up to 30 MB · background processing</p><input id="file" type="file" accept=".pdf,.png,.jpg,.jpeg" multiple></div><div class="meta" style="margin-top:10px">Duplicate bytes in this workspace are acknowledged without creating another record.</div></div><div class="panel"><div class="panel-head"><h2>Documents</h2><button class="secondary small" id="refresh">Refresh</button></div><div id="docList"></div></div></section><section><div class="panel"><h2>Ask your documents</h2><div class="meta" style="margin:-8px 0 12px">Search only Ready documents in the selected client workspace.</div><select id="docFilter"><option value="">All ready documents</option></select><div class="chatbox" id="chat"><div class="empty">Ask a question to retrieve supporting passages and page citations.</div></div><div class="chat-controls"><input id="question" placeholder="e.g. What is the claim deadline for a delayed shipment?"><button id="ask">Ask</button></div><div class="meta">No answer is returned unless a source passage meets the evidence threshold.</div></div><div class="panel"><h2>Workspace controls</h2><div class="meta">New workspaces are available to firm owners/admins. Membership assignment is enforced by the server.</div><div style="display:flex;gap:8px;margin-top:12px"><input id="newClient" placeholder="New client name"><button class="secondary small" id="createClient">Create</button></div></div></section></div></main></div><div id="modal"></div>`;
  $("#logout").onclick = () => {
    token = null;
    location.reload();
  };
  $("#refresh").onclick = loadDocs;
  $("#file").onchange = uploadFiles;
  $("#ask").onclick = ask;
  $("#question").onkeydown = (e) => {
    if (e.key === "Enter") ask();
  };
  $("#createClient").onclick = createClient;
  renderClients();
  loadDocs();
  poller = setInterval(loadDocs, 2500);
}
function renderClients() {
  $("#clientList").innerHTML = clients
    .map(
      (c) =>
        `<button class="client-btn ${c.id === active ? "active" : ""}" data-id="${c.id}"><span class="dot"></span>${esc(c.name)}</button>`,
    )
    .join("");
  document.querySelectorAll(".client-btn").forEach(
    (b) =>
      (b.onclick = () => {
        active = b.dataset.id;
        $("#chat").innerHTML =
          '<div class="empty">New client selected. Chat context is isolated.</div>';
        renderClients();
        loadDocs();
      }),
  );
  $("#clientTitle").textContent =
    clients.find((c) => c.id === active)?.name || "Client workspace";
}
async function loadDocs() {
  if (!active) return;
  try {
    docs = await api(`/api/clients/${active}/documents`);
    $("#docList").innerHTML = docs.length
      ? docs
          .map(
            (d) =>
              `<div class="doc"><div><div class="docname">${esc(d.filename)}</div><div class="meta">${esc(d.stage || "")} ${d.error ? "· " + esc(d.error) : ""}</div></div><div style="display:flex;gap:6px;align-items:center"><span class="status ${d.status}">${d.status}</span><button class="secondary small" data-open="${d.id}">Inspect</button>${d.status === "Failed" ? `<button class="small" data-retry="${d.id}">Retry</button>` : ""}</div></div>`,
          )
          .join("")
      : '<div class="empty">No documents yet. Upload a file to get started.</div>';
    let ready = docs.filter((d) => d.status === "Ready");
    let old = $("#docFilter").value;
    $("#docFilter").innerHTML =
      '<option value="">All ready documents</option>' +
      ready
        .map((d) => `<option value="${d.id}">${esc(d.filename)}</option>`)
        .join("");
    $("#docFilter").value = ready.some((d) => d.id === old) ? old : "";
    document
      .querySelectorAll("[data-open]")
      .forEach((b) => (b.onclick = () => inspect(b.dataset.open)));
    document
      .querySelectorAll("[data-retry]")
      .forEach((b) => (b.onclick = () => retry(b.dataset.retry)));
  } catch (e) {
    toast(e.message);
  }
}
async function uploadFiles(e) {
  for (let f of e.target.files) {
    let fd = new FormData();
    fd.append("file", f);
    try {
      let d = await api(`/api/clients/${active}/documents`, {
        method: "POST",
        body: fd,
      });
      toast(
        d.deduplicated
          ? "Duplicate bytes: existing document reused"
          : "Upload queued: " + d.document_id.slice(0, 13),
      );
    } catch (err) {
      toast(f.name + ": " + err.message);
    }
  }
  e.target.value = "";
  loadDocs();
}
async function retry(id) {
  try {
    await api(`/api/documents/${id}/retry`, { method: "POST" });
    toast("Retry queued");
  } catch (e) {
    toast(e.message);
  }
  loadDocs();
}
async function inspect(id) {
  try {
    let d = await api(`/api/documents/${id}`),
      st = d.structured || {},
      items = st.line_items || [];
    const field = (label, value) =>
      `<div class="field-card"><span>${label}</span><strong>${esc(value || "Not detected")}</strong></div>`;
    const rows = items
      .map(
        (x) =>
          `<tr><td>${esc(x.sku)}</td><td>${esc(x.description)}</td><td>${esc(x.hsn)}</td><td>${esc(x.quantity)} ${esc(x.unit)}</td><td>₹${Number(x.rate).toLocaleString("en-IN", { minimumFractionDigits: 2 })}</td><td>₹${Number(x.taxable).toLocaleString("en-IN", { minimumFractionDigits: 2 })}</td></tr>`,
      )
      .join("");
    $("#modal").innerHTML =
      `<div class="modal"><div class="modal-card inspector"><div class="modal-head"><div><div class="eyebrow" style="margin:0 0 6px">DOCUMENT REVIEW</div><b class="inspector-title">${esc(d.filename)}</b><div class="meta">${d.status} · ${esc(d.id)} · ${d.pages.length} page(s)</div></div><button class="secondary small" id="closeModal">Close</button></div>
  <div class="inspector-actions"><button class="secondary small" id="sourceBtn">↗ Open original source</button><button class="secondary small" id="exportBtn">↓ Download JSON</button><span class="status ${d.status}">${d.status}</span></div>
  <div class="section-kicker">DOCUMENT SUMMARY</div><div class="field-grid">${field("Supplier", st.supplier)}${field("Buyer", st.buyer)}${field("Invoice / document no.", st.invoice_number)}${field("Invoice date", st.invoice_date)}${field("Payment terms", st.payment_terms)}${field("Supplier GSTIN (sample)", st.supplier_gstin)}</div>
  <div class="section-head"><div><div class="section-kicker">PURCHASE DETAILS</div><h3>Extracted line items</h3></div><span class="pill">${items.length} rows detected</span></div>
  ${items.length ? `<div class="table-wrap"><table class="invoice-table"><thead><tr><th>SKU</th><th>Description</th><th>HSN</th><th>Quantity</th><th>Rate</th><th>Taxable amount</th></tr></thead><tbody>${rows}</tbody></table></div>` : `<div class="warn">No line items could be confidently structured for this document. Use Raw extraction to review the source text.</div>`}
  <div class="notice"><strong>Verification note</strong><span>${esc(st.source_note || "Extracted values are suggestions and must be checked against the original document.")}</span></div>
  <div class="section-head"><div><div class="section-kicker">SOURCE TRACEABILITY</div><h3>Page-by-page extraction</h3></div></div>
  ${d.pages.map((p) => `<details class="raw-page"><summary>Page ${p.page_no} ${p.warning ? '<span class="warn-inline">Needs review</span>' : '<span class="ready-inline">Extracted</span>'}</summary>${p.warning ? `<div class="warn">${esc(p.warning)}</div>` : ""}<pre class="page-text">${esc(p.text || "No text extracted")}</pre></details>`).join("") || '<div class="empty">Pages appear here when processing completes.</div>'}
  </div></div>`;
    $("#closeModal").onclick = () => ($("#modal").innerHTML = "");
    $("#sourceBtn").onclick = () => openSource(id);
    $("#exportBtn").onclick = () => openExport(id);
  } catch (e) {
    toast(e.message);
  }
}
async function ask() {
  let q = $("#question").value.trim();
  if (!q) return;
  $("#question").value = "";
  let box = $("#chat");
  if (box.querySelector(".empty")) box.innerHTML = "";
  box.innerHTML += `<div class="bubble user">${esc(q)}</div><div class="bubble">Searching Ready documents…</div>`;
  box.scrollTop = box.scrollHeight;
  try {
    let d = await api(`/api/clients/${active}/chat`, {
      method: "POST",
      body: JSON.stringify({
        question: q,
        document_id: $("#docFilter").value || null,
      }),
    });
    let b = box.lastElementChild;
    b.innerHTML = `<div class="answer-label"><span class="answer-mark">✓</span><span>PRACTICE DESK ANSWER</span><span class="pill">${d.cache_hit ? "Cached" : "Verified retrieval"}</span></div><div class="answer-text">${esc(d.answer).replace(/\\*\\*(.*?)\\*\\*/g, "<strong>$1</strong>")}</div>${d.evidence.length ? `<div class="evidence-heading">SOURCE EVIDENCE <span>${d.evidence.length} citation(s)</span></div>` : ""}${d.evidence.map((x) => `<div class="evidence"><div class="evidence-top"><a href="#" onclick="openSource('${x.document_id}');return false">${esc(x.filename)}</a><span class="page-chip">Page ${x.page}</span></div><p>${esc(x.passage)}</p><div class="evidence-bottom"><span>Relevance ${Math.round(x.score * 100)}%</span><button class="secondary small" onclick="inspect('${x.document_id}')">Inspect document ↗</button></div></div>`).join("")}`;
    box.scrollTop = box.scrollHeight;
  } catch (e) {
    box.lastElementChild.textContent = e.message;
  }
}
async function createClient() {
  let name = $("#newClient").value.trim();
  if (!name) return;
  try {
    let d = await api("/api/clients", {
      method: "POST",
      body: JSON.stringify({ name }),
    });
    clients = await api("/api/clients");
    active = d.id;
    renderClients();
    loadDocs();
    $("#newClient").value = "";
    toast("Workspace created");
  } catch (e) {
    toast(e.message);
  }
}

async function openSource(id) {
  try {
    let r = await fetch(`/api/documents/${id}/file`, {
      headers: { Authorization: "Bearer " + token },
    });
    if (!r.ok) throw Error("Source access denied");
    let b = await r.blob();
    let u = URL.createObjectURL(b);
    window.open(u, "_blank");
    setTimeout(() => URL.revokeObjectURL(u), 60000);
  } catch (e) {
    toast(e.message);
  }
}
async function openExport(id) {
  try {
    let r = await fetch(`/api/documents/${id}/export`, {
      headers: { Authorization: "Bearer " + token },
    });
    if (!r.ok) throw Error("Export access denied");
    let b = await r.blob();
    let u = URL.createObjectURL(b);
    let a = document.createElement("a");
    a.href = u;
    a.download = id + ".json";
    a.click();
    URL.revokeObjectURL(u);
  } catch (e) {
    toast(e.message);
  }
}
