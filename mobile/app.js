/* SnapShelf mobile client — vanilla JS, no build step. */
"use strict";

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => [...document.querySelectorAll(sel)];

const state = {
  bg: { type: "solid", color: "#ffffff" },
  scan: null,               // last /api/scan payload
  sessionId: localStorage.getItem("snapshelf.session") || null,
  counts: {},               // barcode -> units (merged, server-side)
  products: [],             // inventory cache
  scanning: false,
  stream: null,
  ws: null,
  wsRetries: 0,
  lastScanFile: null,
};

/* --------------------------- utilities --------------------------- */

function toast(message, kind = "") {
  const el = $("#toast");
  el.textContent = message;
  el.className = `toast ${kind}`;
  el.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (el.hidden = true), 3200);
}

async function apiJSON(path, options = {}) {
  const res = await fetch(path, options);
  let body = null;
  try { body = await res.json(); } catch { /* non-JSON error body */ }
  if (!res.ok) {
    const detail = body && body.detail ? body.detail : `HTTP ${res.status}`;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return body;
}

function setBusy(busy) {
  $("#scanSpinner").hidden = !busy;
}

/* --------------------------- tabs --------------------------- */

$$(".tabbtn").forEach((btn) => {
  btn.addEventListener("click", () => {
    $$(".tabbtn").forEach((b) => b.classList.toggle("active", b === btn));
    $$(".tab").forEach((t) => t.classList.toggle("active", t.id === `tab-${btn.dataset.tab}`));
    if (btn.dataset.tab !== "count") stopCamera();
  });
});

/* --------------------------- health --------------------------- */

async function loadHealth() {
  try {
    const h = await apiJSON("/api/health");
    $("#healthLine").textContent =
      `${h.commerce} shop · ${h.vlm_model} · vlm ${h.ollama_reachable ? "ready" : "offline"}`;
    $("#invBackend").textContent =
      `backend: ${h.commerce === "shopify" ? "Shopify Admin API" : "mock Shopify (local)"} · model ${h.vlm_model}`;
  } catch (err) {
    $("#healthLine").textContent = `backend unreachable: ${err.message}`;
  }
}

/* --------------------------- realtime websocket --------------------------- */

function connectWS() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws`);
  state.ws = ws;

  ws.onopen = () => {
    state.wsRetries = 0;
    $("#wsStatus").classList.add("on");
  };
  ws.onclose = () => {
    $("#wsStatus").classList.remove("on");
    const delay = Math.min(8000, 500 * 2 ** state.wsRetries++);
    setTimeout(connectWS, delay);
  };
  ws.onerror = () => ws.close();
  ws.onmessage = (msg) => {
    const event = JSON.parse(msg.data);
    if (event.type === "snapshot") {
      state.products = event.products || [];
      if (event.count_sessions) {
        const mine = event.count_sessions[state.sessionId];
        if (mine) state.counts = mine;
      }
      renderInventory();
      renderCounts();
    } else if (event.type === "inventory") {
      upsertProduct(event.product);
      renderInventory(event.product && event.product.barcode);
      toast(`live update: ${event.product.title} → ${event.product.quantity}`, "ok");
    } else if (event.type === "count") {
      if (event.session_id === state.sessionId) {
        state.counts = event.counts || {};
        renderCounts();
      }
    }
  };
}

function upsertProduct(product) {
  const at = product.barcode
    ? state.products.findIndex((p) => p.barcode === product.barcode)
    : state.products.findIndex((p) => p.id === product.id);
  if (at >= 0) state.products[at] = product;
  else state.products.unshift(product);
}

/* --------------------------- scan tab --------------------------- */

$$("#bgChips .chip").forEach((chip) => {
  chip.addEventListener("click", () => {
    $$("#bgChips .chip").forEach((c) => c.classList.toggle("active", c === chip));
    state.bg = JSON.parse(chip.dataset.bg);
    if (state.lastScanFile) rescan(); // re-run with the new backdrop
  });
});

$$(".ptab").forEach((tab) => {
  tab.addEventListener("click", () => {
    $$(".ptab").forEach((t) => t.classList.toggle("active", t === tab));
    const product = tab.dataset.src === "product";
    $("#imgProduct").hidden = !product;
    $("#imgOriginal").hidden = product;
  });
});

function handleScanFile(file) {
  if (!file) return;
  state.lastScanFile = file;
  $("#previewCard").hidden = false;
  $("#imgOriginal").src = URL.createObjectURL(file);
  $$(".ptab").forEach((t) => t.classList.toggle("active", t.dataset.src === "product"));
  $("#imgProduct").hidden = false;
  $("#imgOriginal").hidden = true;
  rescan();
}

async function rescan() {
  const file = state.lastScanFile;
  if (!file) return;
  setBusy(true);
  $("#scanMeta").textContent = "segmenting, reading barcodes and asking the VLM…";
  try {
    const fd = new FormData();
    fd.append("file", file, file.name || "photo.jpg");
    const bg = { ...state.bg, shadow: $("#shadowToggle").checked };
    fd.append("background", JSON.stringify(bg));
    const payload = await apiJSON("/api/scan", { method: "POST", body: fd });
    state.scan = payload;
    renderScan(payload);
  } catch (err) {
    $("#scanMeta").textContent = "";
    toast(`scan failed: ${err.message}`, "error");
  } finally {
    setBusy(false);
  }
}

function renderScan(payload) {
  $("#imgProduct").src = payload.product_image;
  $("#previewCard").hidden = false;

  const t = payload.timings_ms || {};
  const parts = Object.entries(t).map(([k, v]) => `${k} ${Math.round(v)} ms`);
  const qty = payload.quantity == null ? "unknown" : `${payload.quantity} × (${payload.quantity_source})`;
  $("#scanMeta").textContent = `${parts.join(" · ")} · qty ${qty}`;

  const form = $("#catalogForm");
  form.hidden = false;
  const d = payload.draft || {};
  $("#fName").value = d.name || "";
  $("#fCategories").value = (d.categories || []).join(", ");
  $("#fBrand").value = d.brand || "";
  $("#fPrice").value = d.price ?? "";
  $("#fBarcode").value = d.barcode || "";
  $("#fDescription").value = d.description || "";
  $("#fQuantity").value = payload.quantity ?? "";
  $("#qtySource").textContent = payload.quantity_source ? `from ${payload.quantity_source}` : "manual";
  $("#qtySource").className = `badge ${payload.quantity_source === "barcode" ? "barcode" : ""}`;
  $("#barcodeSource").textContent = d.barcode_source || "none found";
  $("#barcodeSource").className = `badge ${d.barcode_source === "zxing" ? "barcode" : d.barcode_source ? "vlm" : ""}`;
  $("#draftSource").textContent = payload.warnings && payload.warnings.length ? "partial" : "vlm draft";

  const warn = $("#scanWarnings");
  if (payload.warnings && payload.warnings.length) {
    warn.hidden = false;
    warn.textContent = payload.warnings.join(" · ");
  } else {
    warn.hidden = true;
  }
}

["scanFile", "scanFileAlt"].forEach((id) => {
  $(`#${id}`).addEventListener("change", (e) => handleScanFile(e.target.files[0]));
});
$("#shadowToggle").addEventListener("change", () => { if (state.lastScanFile) rescan(); });

$("#catalogForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const draft = {
    name: $("#fName").value.trim() || null,
    categories: $("#fCategories").value.split(",").map((s) => s.trim()).filter(Boolean),
    brand: $("#fBrand").value.trim() || null,
    price: $("#fPrice").value === "" ? null : Number($("#fPrice").value),
    barcode: $("#fBarcode").value.trim() || null,
    description: $("#fDescription").value.trim() || null,
    item_count: null,
  };
  const quantity = Number($("#fQuantity").value);
  if (!draft.barcode) { toast("barcode required to sync", "error"); return; }
  try {
    const res = await apiJSON("/api/inventory/sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ draft, quantity }),
    });
    upsertProduct(res.product);
    renderInventory(res.product.barcode);
    toast(`synced "${res.product.title}" × ${res.product.quantity}`, "ok");
    $$('.tabbtn').find((b) => b.dataset.tab === "inventory").click();
  } catch (err) {
    toast(`sync failed: ${err.message}`, "error");
  }
});

/* --------------------------- count tab --------------------------- */

function ensureSession() {
  if (!state.sessionId) {
    state.sessionId = Math.random().toString(36).slice(2, 14);
    localStorage.setItem("snapshelf.session", state.sessionId);
  }
  $("#sessionId").textContent = state.sessionId;
  return state.sessionId;
}

function renderCounts() {
  const tbody = $("#countTable tbody");
  const entries = Object.entries(state.counts).filter(([, n]) => n > 0);
  if (!entries.length) {
    tbody.innerHTML = `<tr><td colspan="2" class="muted">no barcodes seen yet</td></tr>`;
  } else {
    tbody.innerHTML = entries
      .map(([code, n]) => `<tr><td><code>${code}</code></td><td>${n}</td></tr>`)
      .join("");
  }
  const total = entries.reduce((sum, [, n]) => sum + n, 0);
  $("#countTotal").textContent = total;
  $("#syncCount").disabled = entries.length === 0;
}

async function postFrame(dataUrl) {
  const res = await apiJSON("/api/frames", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ image: dataUrl, session_id: ensureSession() }),
  });
  state.counts = res.counts;
  state.sessionId = res.session_id;
  localStorage.setItem("snapshelf.session", state.sessionId);
  $("#sessionId").textContent = state.sessionId;
  renderCounts();
}

function grabFrame() {
  const video = $("#cam");
  const canvas = document.createElement("canvas");
  canvas.width = video.videoWidth;
  canvas.height = video.videoHeight;
  canvas.getContext("2d").drawImage(video, 0, 0);
  return canvas.toDataURL("image/jpeg", 0.82);
}

async function cameraLoop() {
  while (state.scanning) {
    try {
      await postFrame(grabFrame());
    } catch (err) {
      toast(`frame error: ${err.message}`, "error");
    }
    await new Promise((r) => setTimeout(r, 700));
  }
}

async function startCamera() {
  try {
    state.stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 } },
      audio: false,
    });
  } catch (err) {
    toast(`camera unavailable (${err.message}) — use a photo instead`, "error");
    return;
  }
  const video = $("#cam");
  video.srcObject = state.stream;
  video.classList.add("live");
  $("#camPlaceholder").style.display = "none";
  state.scanning = true;
  $("#camToggle").textContent = "⏸ Stop scanning";
  cameraLoop();
}

function stopCamera() {
  state.scanning = false;
  if (state.stream) {
    state.stream.getTracks().forEach((t) => t.stop());
    state.stream = null;
  }
  const video = $("#cam");
  video.classList.remove("live");
  video.srcObject = null;
  $("#camPlaceholder").style.display = "grid";
  $("#camToggle").textContent = "▶ Start scanning";
}

$("#camToggle").addEventListener("click", () => {
  if (state.scanning) stopCamera();
  else startCamera();
});

$("#countFile").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  try {
    const dataUrl = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = () => reject(new Error("could not read file"));
      reader.readAsDataURL(file);
    });
    await postFrame(dataUrl);
    toast("frame counted", "ok");
  } catch (err) {
    toast(`count failed: ${err.message}`, "error");
  }
  e.target.value = "";
});

$("#resetCounts").addEventListener("click", async () => {
  if (!state.sessionId) return;
  try {
    const res = await apiJSON(`/api/frames/${state.sessionId}/reset`, { method: "POST" });
    state.counts = res.counts;
    renderCounts();
  } catch (err) {
    toast(`reset failed: ${err.message}`, "error");
  }
});

$("#syncCount").addEventListener("click", async () => {
  const entries = Object.entries(state.counts).filter(([, n]) => n > 0);
  if (!entries.length) return;
  let synced = 0;
  for (const [barcode, quantity] of entries) {
    try {
      const res = await apiJSON("/api/inventory/sync", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ draft: { barcode }, quantity }),
      });
      upsertProduct(res.product);
      synced += 1;
    } catch (err) {
      toast(`${barcode}: ${err.message}`, "error");
    }
  }
  if (synced) {
    renderInventory();
    toast(`synced ${synced} SKU${synced > 1 ? "s" : ""}`, "ok");
    $$('.tabbtn').find((b) => b.dataset.tab === "inventory").click();
  }
});

/* --------------------------- inventory tab --------------------------- */

function renderInventory(flashBarcode) {
  const list = $("#invList");
  if (!state.products.length) {
    list.innerHTML = `<p class="muted">empty store — sync a listing first</p>`;
    return;
  }
  list.innerHTML = state.products
    .map((p) => {
      const cls = p.quantity === 0 ? "zero" : p.quantity <= 3 ? "low" : "";
      const flash = p.barcode && p.barcode === flashBarcode ? " flash" : "";
      const cats = (p.categories || []).slice(0, 3).join(" · ");
      return `
        <div class="inv-item${flash}" data-barcode="${p.barcode || ""}">
          <div>
            <div class="title">${escapeHtml(p.title)}</div>
            <div class="sub">${escapeHtml(cats || "uncategorised")} · sku ${escapeHtml(p.sku || "—")}${p.price != null ? ` · $${Number(p.price).toFixed(2)}` : ""}</div>
          </div>
          <div class="inv-qty">
            <div class="n ${cls}">${p.quantity}</div>
            <div class="lbl">in stock</div>
          </div>
        </div>`;
    })
    .join("");
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

async function loadInventory() {
  try {
    const res = await apiJSON("/api/inventory");
    state.products = res.products;
    renderInventory();
  } catch (err) {
    toast(`inventory load failed: ${err.message}`, "error");
  }
}

$("#refreshInv").addEventListener("click", loadInventory);

/* --------------------------- boot --------------------------- */

$("#sessionId").textContent = state.sessionId || "—";
if (!state.sessionId) ensureSession();
renderCounts();
loadHealth();
loadInventory();
connectWS();
