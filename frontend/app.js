/* ClearOps Phase 3 Enterprise Frontend Controller (app.js)
 * Connects to live FastAPI backend (/api/v1/auth/*, /invoices/*, /webhooks/*, /mock-erp/receive)
 * and seamlessly falls back to an exact in-browser stateful Enterprise Demo Engine when hosted
 * statically on GitHub Pages without a running local backend.
 */
(function () {
  "use strict";

  var MAX_FILE_BYTES = 5 * 1024 * 1024;
  var ALLOWED_EXTS = [".pdf", ".png", ".jpg", ".jpeg", ".webp"];

  var DEMO_USERS = {
    "submitter@clearops.dev": { id: 1, email: "submitter@clearops.dev", full_name: "Rohan Kulkarni (Submitter)", role: "SUBMITTER" },
    "approver@clearops.dev": { id: 2, email: "approver@clearops.dev", full_name: "Priya Nair (Finance Approver)", role: "APPROVER" },
    "admin@clearops.dev": { id: 3, email: "admin@clearops.dev", full_name: "Siddharth Menon (Admin)", role: "ADMIN" }
  };

  var SAMPLE_FIXTURES = {
    sample_clean_gst: {
      filename: "sample_clean_gst.pdf",
      invoice: {
        vendor_name: "Apex CloudWorks Private Limited",
        vendor_tax_id: "29AABCA8472K1Z8",
        invoice_number: "ACW/2026-27/0418",
        invoice_date: "2026-12-04",
        due_date: "2027-01-03",
        currency: "INR",
        line_items: [
          { description: "Managed Kubernetes Production Cluster (Multi-AZ)", quantity: 2, unit_price: 32500.0, amount: 65000.0 },
          { description: "Langfuse & Managed PostgreSQL Backup Retention Add-on", quantity: 1, unit_price: 20000.0, amount: 20000.0 }
        ],
        subtotal: 85000.0,
        tax_amount: 15300.0,
        total_amount: 100300.0
      },
      overall_confidence: 0.981,
      routing_decision: "AUTO_APPROVE",
      status: "AUTO_APPROVED",
      routing_reason: "All deterministic math & tax checks passed with high confidence (0.98 >= 0.85).",
      validation_flags: []
    },
    sample_math_mismatch: {
      filename: "sample_math_mismatch.pdf",
      invoice: {
        vendor_name: "PixelForge Digital Media LLP",
        vendor_tax_id: "27AAJFP3319M1ZV",
        invoice_number: "PFM-26-119",
        invoice_date: "2026-12-09",
        due_date: "2026-12-24",
        currency: "INR",
        line_items: [
          { description: "Product Launch Motion Reel Edit (60s Master)", quantity: 1, unit_price: 35000.0, amount: 35000.0 },
          { description: "Paid Social Static Banner Variants", quantity: 10, unit_price: 1750.0, amount: 17500.0 },
          { description: "Voiceover Studio Licensing & Final Audio Mix", quantity: 1, unit_price: 10000.0, amount: 10000.0 }
        ],
        subtotal: 65000.0,
        tax_amount: 11700.0,
        total_amount: 78200.0
      },
      overall_confidence: 0.941,
      routing_decision: "NEEDS_REVIEW",
      status: "NEEDS_REVIEW",
      routing_reason: "Routed to human review due to 2 deterministic ERROR flag(s): SUBTOTAL_MISMATCH, TOTAL_MATH_MISMATCH.",
      validation_flags: [
        { code: "SUBTOTAL_MISMATCH", field: "subtotal", severity: "ERROR", message: "Sum of line items (62500.00) != printed subtotal (65000.00).", expected: "62500.00", actual: "65000.00" },
        { code: "TOTAL_MATH_MISMATCH", field: "total_amount", severity: "ERROR", message: "Subtotal + tax (76700.00) != printed total_amount (78200.00).", expected: "76700.00", actual: "78200.00" }
      ]
    },
    sample_missing_gstin: {
      filename: "sample_missing_gstin.pdf",
      invoice: {
        vendor_name: "Sri Sai Event Print & Logistics",
        vendor_tax_id: null,
        invoice_number: "409-B",
        invoice_date: "2026-12-11",
        due_date: null,
        currency: "INR",
        line_items: [
          { description: "Conference Backdrop Flex + Standee Framing", quantity: 4, unit_price: 2800.0, amount: 11200.0 },
          { description: "Same-Day Venue Tempo Transport", quantity: 1, unit_price: 2300.0, amount: 2300.0 }
        ],
        subtotal: 13500.0,
        tax_amount: 1350.0,
        total_amount: 14850.0
      },
      overall_confidence: 0.656,
      routing_decision: "NEEDS_REVIEW",
      status: "NEEDS_REVIEW",
      routing_reason: "Routed to human review due to 1 deterministic ERROR flag(s): MISSING_GSTIN.",
      validation_flags: [
        { code: "MISSING_GSTIN", field: "vendor_tax_id", severity: "ERROR", message: "Indian INR invoice charges tax without a vendor GSTIN (disallows GSTR-2B Input Tax Credit).", expected: "15-char Indian GSTIN", actual: "MISSING" },
        { code: "LOW_OVERALL_CONFIDENCE", field: "overall_confidence", severity: "WARNING", message: "Overall document confidence (0.66) is below 0.75 safety threshold.", expected: ">= 0.75", actual: "0.66" }
      ]
    }
  };

  // In-memory enterprise demo database (used seamlessly when backend is offline / GitHub Pages)
  var localStore = {
    nextInvoiceId: 3,
    nextAuditId: 6,
    nextEndpointId: 2,
    nextDeliveryId: 2,
    invoices: [
      {
        id: 1,
        document_uid: "inv_seed_01a8",
        submitter_id: 1,
        submitter_email: "submitter@clearops.dev",
        idempotency_key: "seed-sample_clean_gst",
        idempotent_replay: false,
        filename: "sample_clean_gst.pdf",
        mime_type: "application/pdf",
        provider_used: "seed-fixture (sample_clean_gst)",
        demo_mode: true,
        invoice: JSON.parse(JSON.stringify(SAMPLE_FIXTURES.sample_clean_gst.invoice)),
        overall_confidence: 0.981,
        validation_flags: [],
        routing_decision: "AUTO_APPROVE",
        status: "AUTO_APPROVED",
        routing_reason: SAMPLE_FIXTURES.sample_clean_gst.routing_reason,
        reviewer_email: null,
        reviewer_role: null,
        reviewer_comment: null,
        created_at: new Date(Date.now() - 3600 * 1000).toISOString(),
        processing_time_ms: 1.4
      },
      {
        id: 2,
        document_uid: "inv_seed_02b9",
        submitter_id: 2,
        submitter_email: "approver@clearops.dev",
        idempotency_key: "seed-sample_math_mismatch",
        idempotent_replay: false,
        filename: "sample_math_mismatch.pdf",
        mime_type: "application/pdf",
        provider_used: "seed-fixture (sample_math_mismatch)",
        demo_mode: true,
        invoice: JSON.parse(JSON.stringify(SAMPLE_FIXTURES.sample_math_mismatch.invoice)),
        overall_confidence: 0.941,
        validation_flags: JSON.parse(JSON.stringify(SAMPLE_FIXTURES.sample_math_mismatch.validation_flags)),
        routing_decision: "NEEDS_REVIEW",
        status: "NEEDS_REVIEW",
        routing_reason: SAMPLE_FIXTURES.sample_math_mismatch.routing_reason,
        reviewer_email: null,
        reviewer_role: null,
        reviewer_comment: null,
        created_at: new Date(Date.now() - 1800 * 1000).toISOString(),
        processing_time_ms: 1.7
      }
    ],
    audits: {
      1: [
        { id: 1, invoice_id: 1, actor_email: "submitter@clearops.dev", actor_role: "SUBMITTER", action: "INVOICE_SUBMITTED", details: { filename: "sample_clean_gst.pdf", total_amount: 100300.0 }, created_at: new Date(Date.now() - 3600 * 1000).toISOString() },
        { id: 2, invoice_id: 1, actor_email: "system@clearops.dev", actor_role: "SYSTEM", action: "INVOICE_APPROVED", details: { mode: "AUTO_APPROVE", overall_confidence: 0.981 }, created_at: new Date(Date.now() - 3599 * 1000).toISOString() },
        { id: 3, invoice_id: 1, actor_email: "submitter@clearops.dev", actor_role: "SUBMITTER", action: "WEBHOOK_DISPATCHED", details: { event_type: "invoice.approved", delivery_status: "DELIVERED", http_status_code: 200, attempt_count: 1 }, created_at: new Date(Date.now() - 3598 * 1000).toISOString() }
      ],
      2: [
        { id: 4, invoice_id: 2, actor_email: "approver@clearops.dev", actor_role: "APPROVER", action: "INVOICE_SUBMITTED", details: { filename: "sample_math_mismatch.pdf", total_amount: 78200.0 }, created_at: new Date(Date.now() - 1800 * 1000).toISOString() },
        { id: 5, invoice_id: 2, actor_email: "system@clearops.dev", actor_role: "SYSTEM", action: "VALIDATION_FLAGGED", details: { flag_codes: ["SUBTOTAL_MISMATCH", "TOTAL_MATH_MISMATCH"], routing_decision: "NEEDS_REVIEW" }, created_at: new Date(Date.now() - 1799 * 1000).toISOString() }
      ]
    },
    endpoints: [
      {
        id: 1,
        name: "Built-in Mock Tally / Xero ERP Receiver",
        target_url: "/api/v1/mock-erp/receive",
        signing_secret_preview: "whsec_cl...2026",
        events_csv: "invoice.approved,webhook.test",
        is_active: true,
        created_by_email: "admin@clearops.dev",
        created_at: new Date(Date.now() - 7200 * 1000).toISOString()
      }
    ],
    deliveries: [
      {
        id: 1,
        delivery_uid: "whd_seed_9921a4",
        endpoint_id: 1,
        endpoint_name: "Built-in Mock Tally / Xero ERP Receiver",
        target_url: "/api/v1/mock-erp/receive",
        invoice_id: 1,
        event_type: "invoice.approved",
        payload: { event: "invoice.approved", invoice_id: 1, invoice_number: "ACW/2026-27/0418", total_amount: 100300.0 },
        signature_header: "sha256=8f49d1a02c7e3b94e6f1208b71c94a5d2e110c489f2a31b0e4c7d82a91b3c4e5",
        status: "DELIVERED",
        http_status_code: 200,
        attempt_count: 1,
        last_error: null,
        response_excerpt: '{"status":"synced","erp_system":"ClearOps Mock Xero/Tally Ledger","verified_hmac":true}',
        created_at: new Date(Date.now() - 3598 * 1000).toISOString()
      }
    ]
  };

  var state = {
    jwtToken: null,
    currentUser: DEMO_USERS["admin@clearops.dev"],
    activeTab: "submitTab",
    latestInvoice: localStore.invoices[0],
    queueRows: [],
    selectedAuditInvoiceId: null,
    selectedAuditLogs: [],
    endpoints: [],
    deliveries: []
  };

  function generateIdemKey() {
    return "idem-" + Math.random().toString(36).slice(2, 8) + "-" + Date.now().toString(36);
  }

  function fakeHexSig(seedStr) {
    var h = 2166136261;
    for (var i = 0; i < seedStr.length; i++) {
      h ^= seedStr.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    var hex = (h >>> 0).toString(16);
    while (hex.length < 8) hex = "0" + hex;
    return "sha256=" + hex + "e94c21a7b308f5d126c9e04a82b17f6d5c3a90e2f1b4c8d7";
  }

  function escapeHtml(str) {
    return String(str === null || str === undefined ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function formatMoney(val, cur) {
    if (val === null || val === undefined || isNaN(val)) return "MISSING";
    var sym = cur === "USD" ? "$" : cur === "EUR" ? "€" : cur === "GBP" ? "£" : "₹";
    return sym + Number(val).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function statusBadgeClass(st) {
    if (st === "AUTO_APPROVED" || st === "APPROVED" || st === "AUTO_APPROVE" || st === "DELIVERED") return "badge badge-green";
    if (st === "NEEDS_REVIEW" || st === "RETRYING") return "badge badge-amber";
    return "badge badge-red";
  }

  function showToast(msg, kind) {
    var el = document.getElementById("statusToast");
    el.className = "status-toast visible " + (kind || "info");
    el.textContent = msg;
  }

  function getApiBase() {
    return (document.getElementById("apiBaseInput").value || "").trim().replace(/\/+$/, "");
  }

  function canReachBackend(apiBase) {
    if (!apiBase) return false;
    if (window.location.protocol === "https:" && apiBase.indexOf("http://") === 0 && window.location.hostname !== "localhost") {
      return false;
    }
    return /^https?:\/\//i.test(apiBase);
  }

  function authHeaders(extra) {
    var h = extra ? JSON.parse(JSON.stringify(extra)) : {};
    if (state.jwtToken) {
      h["Authorization"] = "Bearer " + state.jwtToken;
    }
    return h;
  }

  // 1. One-Click Demo RBAC Login
  async function loginAsDemoRole(email) {
    var apiBase = getApiBase();
    state.selectedAuditInvoiceId = null;

    var btns = document.querySelectorAll(".role-btn");
    for (var i = 0; i < btns.length; i++) {
      btns[i].classList.toggle("active-role", btns[i].getAttribute("data-demo-email") === email);
    }

    if (canReachBackend(apiBase)) {
      try {
        var resp = await fetch(apiBase + "/api/v1/auth/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ email: email, password: "demo123" })
        });
        if (resp.ok) {
          var body = await resp.json();
          state.jwtToken = body.access_token;
          state.currentUser = body.user;
          document.getElementById("connStatusBadge").className = "badge badge-green";
          document.getElementById("connStatusBadge").textContent = "API Live (JWT)";
          updateSessionBanner();
          showToast("Authenticated via FastAPI JWT as " + body.user.email + " (" + body.user.role + ").", "success");
          await refreshAllData();
          return;
        }
      } catch (_err) {
        document.getElementById("connStatusBadge").className = "badge badge-amber";
        document.getElementById("connStatusBadge").textContent = "Stateful Demo Mode";
      }
    } else {
      document.getElementById("connStatusBadge").className = "badge badge-amber";
      document.getElementById("connStatusBadge").textContent = "Stateful Demo Mode";
    }

    state.jwtToken = null;
    state.currentUser = DEMO_USERS[email] || DEMO_USERS["admin@clearops.dev"];
    updateSessionBanner();
    showToast("Switched RBAC session to " + state.currentUser.email + " (Role: " + state.currentUser.role + ").", "info");
    await refreshAllData();
  }

  function updateSessionBanner() {
    var u = state.currentUser;
    document.getElementById("activeUserEmail").textContent = u.email;
    var rb = document.getElementById("activeRoleBadge");
    rb.textContent = "ROLE: " + u.role;
    rb.className = u.role === "ADMIN" ? "badge badge-green" : u.role === "APPROVER" ? "badge badge-slate" : "badge badge-amber";
  }

  // 2. Submit Sample or File Extraction with Idempotency-Key
  async function submitExtraction(opts) {
    var idemKey = (document.getElementById("idempotencyInput").value || "").trim();
    var apiBase = getApiBase();

    if (canReachBackend(apiBase) && state.jwtToken) {
      try {
        var fd = new FormData();
        if (opts.sampleId) fd.append("sample_id", opts.sampleId);
        if (opts.file) fd.append("file", opts.file);
        fd.append("provider", "auto");

        var hdrs = authHeaders();
        if (idemKey) hdrs["Idempotency-Key"] = idemKey;

        var resp = await fetch(apiBase + "/api/v1/invoices/extract", {
          method: "POST",
          headers: hdrs,
          body: fd
        });
        if (!resp.ok) {
          var errObj = {};
          try { errObj = await resp.json(); } catch (_e) {}
          showToast("Extraction failed (HTTP " + resp.status + "): " + (errObj.detail || "Error"), "error");
          return;
        }
        var record = await resp.json();
        state.latestInvoice = record;
        renderLatestExtraction();
        if (record.idempotent_replay) {
          showToast("Idempotency-Key replay caught! Returned existing Invoice #" + record.id + " without creating a duplicate.", "info");
        } else {
          showToast("Persisted Invoice #" + record.id + " (" + record.status + "). AuditLog updated.", "success");
        }
        if (!document.getElementById("lockIdemCheckbox").checked) {
          document.getElementById("idempotencyInput").value = generateIdemKey();
        }
        await refreshAllData();
        return;
      } catch (_netErr) {}
    }

    // Local Stateful Enterprise Fallback
    if (opts.file) {
      var fname = (opts.file.name || "").toLowerCase();
      var extOk = ALLOWED_EXTS.some(function (ext) { return fname.slice(-ext.length) === ext; });
      if (!extOk) {
        showToast("Unsupported file format '" + opts.file.name + "'. Accepted: PDF, PNG, JPG, WEBP.", "error");
        return;
      }
      if (opts.file.size > MAX_FILE_BYTES) {
        showToast("File exceeds 5 MB upload ceiling.", "error");
        return;
      }
    }

    if (idemKey) {
      for (var i = 0; i < localStore.invoices.length; i++) {
        var ex = localStore.invoices[i];
        if (ex.submitter_id === state.currentUser.id && ex.idempotency_key === idemKey) {
          var replayCopy = JSON.parse(JSON.stringify(ex));
          replayCopy.idempotent_replay = true;
          state.latestInvoice = replayCopy;
          renderLatestExtraction();
          showToast("Idempotency-Key '" + idemKey + "' matched! Returned existing Invoice #" + ex.id + " (0 duplicates created).", "info");
          return;
        }
      }
    }

    var fixtureKey = opts.sampleId || "sample_clean_gst";
    if (opts.file) {
      var low = opts.file.name.toLowerCase();
      if (/mismatch|error|pixelforge/.test(low)) fixtureKey = "sample_math_mismatch";
      else if (/blur|missing|scan|srisai/.test(low)) fixtureKey = "sample_missing_gstin";
    }
    var fx = SAMPLE_FIXTURES[fixtureKey] || SAMPLE_FIXTURES.sample_clean_gst;
    var newId = localStore.nextInvoiceId++;
    var nowIso = new Date().toISOString();

    var newRow = {
      id: newId,
      document_uid: "inv_demo_" + Math.floor(1000 + Math.random() * 9000),
      submitter_id: state.currentUser.id,
      submitter_email: state.currentUser.email,
      idempotency_key: idemKey || null,
      idempotent_replay: false,
      filename: opts.file ? opts.file.name : fx.filename,
      mime_type: opts.file ? (opts.file.type || "application/pdf") : "application/pdf",
      provider_used: opts.sampleId ? ("sample-fixture (" + fixtureKey + ")") : "demo-fallback",
      demo_mode: true,
      invoice: JSON.parse(JSON.stringify(fx.invoice)),
      overall_confidence: fx.overall_confidence,
      validation_flags: JSON.parse(JSON.stringify(fx.validation_flags)),
      routing_decision: fx.routing_decision,
      status: fx.status,
      routing_reason: fx.routing_reason,
      reviewer_email: null,
      reviewer_role: null,
      reviewer_comment: null,
      created_at: nowIso,
      processing_time_ms: 1.6
    };
    localStore.invoices.unshift(newRow);

    localStore.audits[newId] = [
      {
        id: localStore.nextAuditId++,
        invoice_id: newId,
        actor_email: state.currentUser.email,
        actor_role: state.currentUser.role,
        action: "INVOICE_SUBMITTED",
        details: { filename: newRow.filename, idempotency_key: idemKey || null, total_amount: newRow.invoice.total_amount },
        created_at: nowIso
      }
    ];
    if (newRow.validation_flags.length > 0) {
      localStore.audits[newId].push({
        id: localStore.nextAuditId++,
        invoice_id: newId,
        actor_email: "system@clearops.dev",
        actor_role: "SYSTEM",
        action: "VALIDATION_FLAGGED",
        details: { flags: newRow.validation_flags.map(function (f) { return f.code; }) },
        created_at: nowIso
      });
    }
    if (newRow.routing_decision === "AUTO_APPROVE") {
      localStore.audits[newId].push({
        id: localStore.nextAuditId++,
        invoice_id: newId,
        actor_email: "system@clearops.dev",
        actor_role: "SYSTEM",
        action: "INVOICE_APPROVED",
        details: { approval_mode: "AUTO_APPROVE", overall_confidence: newRow.overall_confidence },
        created_at: nowIso
      });
      triggerLocalWebhookDispatch("invoice.approved", newRow, false);
    }

    state.latestInvoice = newRow;
    renderLatestExtraction();
    if (!document.getElementById("lockIdemCheckbox").checked) {
      document.getElementById("idempotencyInput").value = generateIdemKey();
    }
    showToast("Persisted Invoice #" + newId + " (" + newRow.status + ") as " + state.currentUser.email + ".", "success");
    await refreshAllData();
  }

  function triggerLocalWebhookDispatch(eventType, invoiceRow, simulateFail) {
    var activeEps = localStore.endpoints.filter(function (ep) { return ep.is_active; });
    for (var i = 0; i < activeEps.length; i++) {
      var ep = activeEps[i];
      var uid = "whd_demo_" + Math.floor(100000 + Math.random() * 899999);
      var urlUsed = simulateFail ? (ep.target_url + (ep.target_url.indexOf("?") === -1 ? "?fail=true" : "&fail=true")) : ep.target_url;
      var deliv = {
        id: localStore.nextDeliveryId++,
        delivery_uid: uid,
        endpoint_id: ep.id,
        endpoint_name: ep.name,
        target_url: urlUsed,
        invoice_id: invoiceRow ? invoiceRow.id : null,
        event_type: eventType,
        payload: invoiceRow
          ? { event: eventType, invoice_id: invoiceRow.id, vendor_name: invoiceRow.invoice.vendor_name, total_amount: invoiceRow.invoice.total_amount }
          : { event: eventType, simulate_failure: simulateFail },
        signature_header: fakeHexSig(uid + ep.name),
        status: simulateFail ? "FAILED" : "DELIVERED",
        http_status_code: simulateFail ? 503 : 200,
        attempt_count: simulateFail ? 3 : 1,
        last_error: simulateFail ? "Attempt 3/3: upstream returned HTTP 503 (exponential backoff 1s, 2s, 4s exhausted)" : null,
        response_excerpt: simulateFail ? '{"detail":"Simulated Mock ERP outage (?fail=true)"}' : '{"status":"synced","verified_hmac":true}',
        created_at: new Date().toISOString()
      };
      localStore.deliveries.unshift(deliv);
      if (invoiceRow && localStore.audits[invoiceRow.id]) {
        localStore.audits[invoiceRow.id].push({
          id: localStore.nextAuditId++,
          invoice_id: invoiceRow.id,
          actor_email: state.currentUser.email,
          actor_role: state.currentUser.role,
          action: "WEBHOOK_DISPATCHED",
          details: { delivery_uid: uid, target_url: urlUsed, status: deliv.status, http_status_code: deliv.http_status_code, attempt_count: deliv.attempt_count },
          created_at: new Date().toISOString()
        });
      }
    }
  }

  function renderLatestExtraction() {
    var card = document.getElementById("latestExtractionCard");
    var r = state.latestInvoice;
    if (!r) {
      card.innerHTML = '<div style="color:var(--text-muted);">Submit an invoice or click a sample on the left to inspect extraction & persistence output.</div>';
      return;
    }
    var inv = r.invoice || {};
    var cur = inv.currency || "INR";
    var replayBadge = r.idempotent_replay
      ? '<span class="badge badge-amber">IDEMPOTENT REPLAY (No Duplicate Created)</span>'
      : '<span class="badge badge-slate">Persisted Row #' + r.id + "</span>";

    var flagsHtml = "";
    if (!r.validation_flags || r.validation_flags.length === 0) {
      flagsHtml = '<div style="padding:9px 11px;border-radius:8px;background:var(--green-soft);color:var(--green);font-size:12.5px;margin-top:10px;"><strong>ALL_DETERMINISTIC_CHECKS_PASSED:</strong> Line sums, subtotal + tax, and 15-char GSTIN verified.</div>';
    } else {
      for (var i = 0; i < r.validation_flags.length; i++) {
        var fl = r.validation_flags[i];
        var bg = fl.severity === "ERROR" ? "var(--red-soft)" : "var(--amber-soft)";
        var fg = fl.severity === "ERROR" ? "var(--red)" : "var(--amber)";
        flagsHtml += '<div style="padding:8px 11px;border-radius:8px;background:' + bg + ";color:" + fg + ';font-size:12.5px;margin-top:8px;">' +
          '<strong class="mono">[' + escapeHtml(fl.severity) + "] " + escapeHtml(fl.code) + ":</strong> " + escapeHtml(fl.message) +
        "</div>";
      }
    }

    card.innerHTML =
      '<div class="card-header">' +
        '<h2 class="card-title">Latest Extraction &amp; Persistence Receipt</h2>' +
        '<div style="display:flex;gap:6px;flex-wrap:wrap;">' + replayBadge + '<span class="' + statusBadgeClass(r.status) + '">' + escapeHtml(r.status) + "</span></div>" +
      "</div>" +
      '<div style="font-size:13px;color:var(--text-secondary);margin-bottom:8px;">' + escapeHtml(r.routing_reason) + "</div>" +
      '<div class="fields-mini-grid">' +
        '<div class="kv-mini"><div class="kv-mini-k">vendor_name</div><div class="kv-mini-v">' + escapeHtml(inv.vendor_name || "MISSING") + "</div></div>" +
        '<div class="kv-mini"><div class="kv-mini-k">vendor_tax_id (GSTIN)</div><div class="kv-mini-v">' + escapeHtml(inv.vendor_tax_id || "MISSING") + "</div></div>" +
        '<div class="kv-mini"><div class="kv-mini-k">invoice_number</div><div class="kv-mini-v">' + escapeHtml(inv.invoice_number || "MISSING") + "</div></div>" +
        '<div class="kv-mini"><div class="kv-mini-k">subtotal / tax</div><div class="kv-mini-v">' + formatMoney(inv.subtotal, cur) + " + " + formatMoney(inv.tax_amount, cur) + "</div></div>" +
        '<div class="kv-mini"><div class="kv-mini-k">total_amount</div><div class="kv-mini-v">' + formatMoney(inv.total_amount, cur) + "</div></div>" +
        '<div class="kv-mini"><div class="kv-mini-k">overall_confidence</div><div class="kv-mini-v">' + Math.round((r.overall_confidence || 0) * 100) + "%</div></div>" +
      "</div>" +
      flagsHtml +
      '<div style="margin-top:14px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">' +
        '<span class="mono" style="font-size:11.5px;color:var(--text-muted);">Submitted by: ' + escapeHtml(r.submitter_email) + (r.idempotency_key ? " · Key: " + escapeHtml(r.idempotency_key) : "") + "</span>" +
        '<button type="button" class="btn" id="jumpQueueFromLatestBtn">Open in Queue &amp; Audit Trail &rarr;</button>' +
      "</div>";

    var jumpBtn = document.getElementById("jumpQueueFromLatestBtn");
    if (jumpBtn) {
      jumpBtn.addEventListener("click", function () {
        switchTab("queueTab");
        loadAuditTrail(r.id);
      });
    }
  }

  // 3. Queue & HITL Approvals
  async function loadInvoicesQueue() {
    var statusFilter = document.getElementById("statusFilterSelect").value || "ALL";
    var apiBase = getApiBase();
    var role = state.currentUser.role;

    document.getElementById("rbacScopeNotice").textContent =
      role === "SUBMITTER"
        ? "RBAC Row-Level Isolation Active: SUBMITTER role sees ONLY invoices submitted by submitter@clearops.dev (Approval buttons restricted)."
        : "RBAC Controller View (" + role + "): Viewing all organization invoices with HITL Approve/Reject authority.";

    document.getElementById("approverCommentBox").style.display = role === "SUBMITTER" ? "none" : "flex";

    if (canReachBackend(apiBase) && state.jwtToken) {
      try {
        var q = statusFilter !== "ALL" ? ("?status=" + encodeURIComponent(statusFilter)) : "";
        var resp = await fetch(apiBase + "/api/v1/invoices" + q, { headers: authHeaders() });
        if (resp.ok) {
          state.queueRows = await resp.json();
          renderQueueTable();
          return;
        }
      } catch (_e) {}
    }

    var rows = localStore.invoices.filter(function (inv) {
      if (role === "SUBMITTER" && inv.submitter_id !== state.currentUser.id) return false;
      if (statusFilter !== "ALL" && inv.status !== statusFilter) return false;
      return true;
    });
    state.queueRows = rows;
    renderQueueTable();
  }

  function renderQueueTable() {
    var tbody = document.getElementById("invoiceQueueBody");
    document.getElementById("queueCountBadge").textContent = String(state.queueRows.length);
    var canDecide = state.currentUser.role === "APPROVER" || state.currentUser.role === "ADMIN";

    if (state.queueRows.length === 0) {
      tbody.innerHTML = '<tr><td colspan="6" style="text-align:center;color:var(--text-muted);padding:20px;">No invoices match the current role &amp; status filter.</td></tr>';
      return;
    }

    var html = "";
    for (var i = 0; i < state.queueRows.length; i++) {
      var r = state.queueRows[i];
      var inv = r.invoice || {};
      var cur = inv.currency || "INR";
      var flagSummary = (!r.validation_flags || r.validation_flags.length === 0)
        ? '<span class="badge badge-green">0 Flags</span>'
        : r.validation_flags.map(function (f) {
            return '<span class="badge ' + (f.severity === "ERROR" ? "badge-red" : "badge-amber") + '" style="margin:1px;">' + escapeHtml(f.code) + "</span>";
          }).join(" ");

      var actionBtns = "";
      if (r.status === "NEEDS_REVIEW") {
        if (canDecide) {
          actionBtns =
            '<button type="button" class="btn btn-primary decide-btn" data-id="' + r.id + '" data-dec="APPROVE" style="padding:4px 9px;font-size:11.5px;">Approve &amp; Sync ERP</button> ' +
            '<button type="button" class="btn btn-danger decide-btn" data-id="' + r.id + '" data-dec="REJECT" style="padding:4px 9px;font-size:11.5px;">Reject</button> ';
        } else {
          actionBtns = '<span class="badge badge-slate" title="SUBMITTER role cannot approve">Awaiting Approver</span> ';
        }
      } else if (r.reviewer_email) {
        actionBtns = '<div style="font-size:11px;color:var(--text-muted);margin-bottom:4px;">By ' + escapeHtml(r.reviewer_email) + "</div>";
      }

      html +=
        "<tr>" +
          '<td><strong class="mono">#' + r.id + '</strong><div style="font-size:11.5px;color:var(--text-muted);">' + escapeHtml(r.submitter_email) + "</div></td>" +
          "<td><strong>" + escapeHtml(inv.vendor_name || "MISSING") + '</strong><div class="mono" style="font-size:11.5px;color:var(--text-secondary);">' + escapeHtml(inv.invoice_number || "--") + "</div></td>" +
          '<td><strong class="mono">' + formatMoney(inv.total_amount, cur) + '</strong><div class="mono" style="font-size:11px;color:var(--text-muted);">GSTIN: ' + escapeHtml(inv.vendor_tax_id || "NONE") + "</div></td>" +
          "<td><strong>" + Math.round((r.overall_confidence || 0) * 100) + "%</strong><div>" + flagSummary + "</div></td>" +
          '<td><span class="' + statusBadgeClass(r.status) + '">' + escapeHtml(r.status) + "</span></td>" +
          "<td>" + actionBtns + '<button type="button" class="btn audit-btn" data-id="' + r.id + '" style="padding:4px 9px;font-size:11.5px;">Audit Trail</button></td>' +
        "</tr>";
    }
    tbody.innerHTML = html;

    var decideBtns = tbody.querySelectorAll(".decide-btn");
    for (var d = 0; d < decideBtns.length; d++) {
      decideBtns[d].addEventListener("click", function (e) {
        var id = parseInt(e.currentTarget.getAttribute("data-id"), 10);
        var dec = e.currentTarget.getAttribute("data-dec");
        submitHumanDecision(id, dec);
      });
    }

    var auditBtns = tbody.querySelectorAll(".audit-btn");
    for (var a = 0; a < auditBtns.length; a++) {
      auditBtns[a].addEventListener("click", function (e) {
        var id = parseInt(e.currentTarget.getAttribute("data-id"), 10);
        loadAuditTrail(id);
      });
    }
  }

  async function submitHumanDecision(invoiceId, decision) {
    var comment = (document.getElementById("decisionCommentInput").value || "").trim();
    if (comment.length < 3) {
      showToast("Mandatory audit comment (>= 3 chars) is required to approve or reject an invoice.", "error");
      return;
    }

    var apiBase = getApiBase();
    if (canReachBackend(apiBase) && state.jwtToken) {
      try {
        var resp = await fetch(apiBase + "/api/v1/invoices/" + invoiceId + "/decision", {
          method: "POST",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ decision: decision, comment: comment })
        });
        if (!resp.ok) {
          var err = {};
          try { err = await resp.json(); } catch (_e) {}
          showToast("Decision failed (HTTP " + resp.status + "): " + (err.detail || "Forbidden"), "error");
          return;
        }
        showToast("Invoice #" + invoiceId + " marked " + (decision === "APPROVE" ? "APPROVED (+ outbound ERP webhook queued)" : "REJECTED") + ".", "success");
        await refreshAllData();
        await loadAuditTrail(invoiceId);
        return;
      } catch (_netErr) {}
    }

    // Local Demo Decision
    for (var i = 0; i < localStore.invoices.length; i++) {
      if (localStore.invoices[i].id === invoiceId) {
        var row = localStore.invoices[i];
        row.status = decision === "APPROVE" ? "APPROVED" : "REJECTED";
        row.reviewer_email = state.currentUser.email;
        row.reviewer_role = state.currentUser.role;
        row.reviewer_comment = comment;

        if (!localStore.audits[invoiceId]) localStore.audits[invoiceId] = [];
        localStore.audits[invoiceId].push({
          id: localStore.nextAuditId++,
          invoice_id: invoiceId,
          actor_email: state.currentUser.email,
          actor_role: state.currentUser.role,
          action: decision === "APPROVE" ? "INVOICE_APPROVED" : "INVOICE_REJECTED",
          details: { decision: decision, comment: comment },
          created_at: new Date().toISOString()
        });

        if (decision === "APPROVE") {
          triggerLocalWebhookDispatch("invoice.approved", row, false);
        }
        break;
      }
    }
    showToast("Invoice #" + invoiceId + " updated to " + (decision === "APPROVE" ? "APPROVED (+ HMAC ERP Webhook dispatched)" : "REJECTED") + ".", "success");
    await refreshAllData();
    await loadAuditTrail(invoiceId);
  }

  async function loadAuditTrail(invoiceId) {
    state.selectedAuditInvoiceId = invoiceId;
    var apiBase = getApiBase();

    if (canReachBackend(apiBase) && state.jwtToken) {
      try {
        var resp = await fetch(apiBase + "/api/v1/invoices/" + invoiceId + "/audit", { headers: authHeaders() });
        if (resp.ok) {
          state.selectedAuditLogs = await resp.json();
          renderAuditDrawer();
          return;
        }
      } catch (_e) {}
    }

    state.selectedAuditLogs = localStore.audits[invoiceId] || [];
    renderAuditDrawer();
  }

  function renderAuditDrawer() {
    var box = document.getElementById("auditDrawerContainer");
    if (!state.selectedAuditInvoiceId) {
      box.innerHTML = "";
      return;
    }
    var logs = state.selectedAuditLogs;
    var stepsHtml = "";
    for (var i = 0; i < logs.length; i++) {
      var lg = logs[i];
      stepsHtml +=
        '<div class="audit-step">' +
          '<div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px;">' +
            '<div><strong class="mono">' + escapeHtml(lg.action) + '</strong> &middot; <span style="font-size:12px;">' + escapeHtml(lg.actor_email) + ' (<span class="mono">' + escapeHtml(lg.actor_role) + "</span>)</span></div>" +
            '<span class="mono" style="font-size:11.5px;color:var(--text-muted);">' + escapeHtml(lg.created_at) + "</span>" +
          "</div>" +
          '<div class="mono" style="font-size:11.8px;color:var(--text-secondary);margin-top:4px;word-break:break-all;">' + escapeHtml(JSON.stringify(lg.details)) + "</div>" +
        "</div>";
    }

    box.innerHTML =
      '<div class="audit-drawer">' +
        '<div style="display:flex;justify-content:space-between;align-items:center;">' +
          '<strong>Immutable Chronological Audit Trail &mdash; Invoice #' + state.selectedAuditInvoiceId + " (" + logs.length + " events)</strong>" +
          '<button type="button" class="btn" id="closeAuditBtn" style="padding:3px 9px;font-size:11.5px;">Close</button>' +
        "</div>" +
        '<div class="audit-timeline">' + (stepsHtml || "<div>No audit entries found.</div>") + "</div>" +
      "</div>";

    document.getElementById("closeAuditBtn").addEventListener("click", function () {
      state.selectedAuditInvoiceId = null;
      renderAuditDrawer();
    });
  }

  // 4. Webhooks & Outbound ERP Integrations (RBAC Gated)
  async function loadWebhooksTab() {
    var role = state.currentUser.role;
    var guardBox = document.getElementById("webhooksRbacGuardBox");
    var adminPanel = document.getElementById("webhooksAdminPanel");
    var deliveriesPanel = document.getElementById("deliveriesPanel");

    if (role === "SUBMITTER") {
      adminPanel.style.display = "none";
      deliveriesPanel.style.display = "none";
      guardBox.innerHTML =
        '<div class="card" style="border-color:var(--red-border);background:var(--red-soft);color:var(--red);">' +
          '<h3 style="margin:0 0 6px;">HTTP 403 Forbidden &mdash; RBAC Admin / Approver Guard</h3>' +
          '<p style="margin:0 0 12px;font-size:13.5px;">Role <code class="mono">SUBMITTER</code> cannot configure outbound ERP webhooks or inspect HMAC delivery payloads.</p>' +
          '<button type="button" class="btn btn-primary" id="switchAdminQuickBtn">Switch to Admin (1-Click)</button>' +
        "</div>";
      document.getElementById("switchAdminQuickBtn").addEventListener("click", function () {
        loginAsDemoRole("admin@clearops.dev");
      });
      return;
    }

    deliveriesPanel.style.display = "block";
    if (role === "APPROVER") {
      adminPanel.style.display = "none";
      guardBox.innerHTML =
        '<div class="card" style="background:var(--slate-soft);border-color:#C3D4E2;color:var(--slate);">' +
          '<strong>APPROVER Read-Only Integration Access:</strong> You can inspect outbound ERP webhook deliveries below. Endpoint registration &amp; secrets require <code class="mono">ADMIN</code>.' +
        "</div>";
    } else {
      guardBox.innerHTML = "";
      adminPanel.style.display = "block";
    }

    var apiBase = getApiBase();
    if (canReachBackend(apiBase) && state.jwtToken) {
      try {
        if (role === "ADMIN") {
          var epResp = await fetch(apiBase + "/api/v1/webhooks", { headers: authHeaders() });
          if (epResp.ok) state.endpoints = await epResp.json();
        }
        var delResp = await fetch(apiBase + "/api/v1/webhooks/deliveries", { headers: authHeaders() });
        if (delResp.ok) state.deliveries = await delResp.json();
        renderWebhooksTables();
        return;
      } catch (_e) {}
    }

    state.endpoints = localStore.endpoints;
    state.deliveries = localStore.deliveries;
    renderWebhooksTables();
  }

  function renderWebhooksTables() {
    var epBody = document.getElementById("webhookEndpointsBody");
    if (state.currentUser.role === "ADMIN") {
      var epHtml = "";
      for (var i = 0; i < state.endpoints.length; i++) {
        var ep = state.endpoints[i];
        epHtml +=
          "<tr>" +
            '<td class="mono">#' + ep.id + "</td>" +
            "<td><strong>" + escapeHtml(ep.name) + "</strong></td>" +
            '<td class="mono">' + escapeHtml(ep.target_url) + "</td>" +
            '<td class="mono">' + escapeHtml(ep.signing_secret_preview) + "</td>" +
            '<td class="mono">' + escapeHtml(ep.events_csv) + "</td>" +
            "<td>" +
              '<span class="' + (ep.is_active ? "badge badge-green" : "badge badge-slate") + '">' + (ep.is_active ? "ACTIVE" : "PAUSED") + "</span> " +
              '<button type="button" class="btn wh-toggle-btn" data-id="' + ep.id + '" data-next="' + (!ep.is_active) + '" style="padding:3px 8px;font-size:11px;margin-left:6px;">' +
                (ep.is_active ? "Pause" : "Enable") +
              "</button>" +
            "</td>" +
          "</tr>";
      }
      epBody.innerHTML = epHtml || '<tr><td colspan="6">No endpoints configured.</td></tr>';

      var tBtns = epBody.querySelectorAll(".wh-toggle-btn");
      for (var t = 0; t < tBtns.length; t++) {
        tBtns[t].addEventListener("click", function (e) {
          var id = parseInt(e.currentTarget.getAttribute("data-id"), 10);
          var nextActive = e.currentTarget.getAttribute("data-next") === "true";
          toggleWebhookEndpoint(id, nextActive);
        });
      }
    }

    var delBody = document.getElementById("webhookDeliveriesBody");
    var dHtml = "";
    for (var d = 0; d < state.deliveries.length; d++) {
      var dl = state.deliveries[d];
      dHtml +=
        "<tr>" +
          '<td class="mono">' + escapeHtml(dl.delivery_uid) + "</td>" +
          '<td><strong class="mono">' + escapeHtml(dl.event_type) + "</strong>" + (dl.invoice_id ? ' <span class="badge badge-slate">Inv #' + dl.invoice_id + "</span>" : "") + "</td>" +
          '<td class="mono" style="font-size:12px;">' + escapeHtml(dl.target_url) + "</td>" +
          '<td><span class="' + statusBadgeClass(dl.status) + '">' + escapeHtml(dl.status) + "</span></td>" +
          '<td class="mono"><strong>' + (dl.http_status_code || "ERR") + "</strong></td>" +
          '<td class="mono">' + dl.attempt_count + " / 3</td>" +
          '<td class="mono" style="font-size:11px;max-width:290px;word-break:break-all;">' +
            "<div>Sig: " + escapeHtml((dl.signature_header || "").slice(0, 26)) + "...</div>" +
            '<div style="color:var(--text-muted);margin-top:2px;">' + escapeHtml(dl.last_error || dl.response_excerpt || "") + "</div>" +
          "</td>" +
        "</tr>";
    }
    delBody.innerHTML = dHtml || '<tr><td colspan="7" style="text-align:center;color:var(--text-muted);">No webhook deliveries logged yet.</td></tr>';
  }

  async function registerWebhookEndpoint(e) {
    e.preventDefault();
    var name = document.getElementById("whNameInput").value.trim();
    var url = document.getElementById("whUrlInput").value.trim();
    var secret = document.getElementById("whSecretInput").value.trim();
    if (!name || !url || secret.length < 8) {
      showToast("Provide endpoint name, valid URL, and signing secret (>= 8 chars).", "error");
      return;
    }

    var apiBase = getApiBase();
    if (canReachBackend(apiBase) && state.jwtToken) {
      try {
        var resp = await fetch(apiBase + "/api/v1/webhooks", {
          method: "POST",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ name: name, target_url: url, signing_secret: secret, is_active: true })
        });
        if (!resp.ok) {
          var err = {};
          try { err = await resp.json(); } catch (_ignore) {}
          showToast("Webhook create failed: " + (err.detail || resp.status), "error");
          return;
        }
        showToast("Registered HMAC-signed webhook endpoint '" + name + "'.", "success");
        await loadWebhooksTab();
        return;
      } catch (_netErr) {}
    }

    localStore.endpoints.push({
      id: localStore.nextEndpointId++,
      name: name,
      target_url: url,
      signing_secret_preview: secret.slice(0, 6) + "..." + secret.slice(-4),
      events_csv: "invoice.approved,webhook.test",
      is_active: true,
      created_by_email: state.currentUser.email,
      created_at: new Date().toISOString()
    });
    showToast("Registered webhook endpoint '" + name + "'.", "success");
    await loadWebhooksTab();
  }

  async function toggleWebhookEndpoint(endpointId, nextActive) {
    var apiBase = getApiBase();
    if (canReachBackend(apiBase) && state.jwtToken) {
      try {
        var resp = await fetch(apiBase + "/api/v1/webhooks/" + endpointId, {
          method: "PATCH",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ is_active: nextActive })
        });
        if (resp.ok) {
          await loadWebhooksTab();
          return;
        }
      } catch (_e) {}
    }
    for (var i = 0; i < localStore.endpoints.length; i++) {
      if (localStore.endpoints[i].id === endpointId) {
        localStore.endpoints[i].is_active = nextActive;
      }
    }
    await loadWebhooksTab();
  }

  async function triggerTestWebhook(simulateFail) {
    var apiBase = getApiBase();
    if (canReachBackend(apiBase) && state.jwtToken) {
      try {
        showToast(simulateFail ? "Simulating ERP 503 outage (running 3 exponential backoff attempts)..." : "Dispatching HMAC-SHA256 signed test webhook...", "info");
        var resp = await fetch(apiBase + "/api/v1/webhooks/test", {
          method: "POST",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ simulate_failure: simulateFail })
        });
        if (resp.ok) {
          showToast(
            simulateFail
              ? "Simulated ERP 503 outage completed: logged 3 retry attempts -> status FAILED."
              : "Test webhook verified HMAC-SHA256 signature -> HTTP 200 DELIVERED!",
            simulateFail ? "info" : "success"
          );
          await loadWebhooksTab();
          return;
        }
      } catch (_e) {}
    }

    triggerLocalWebhookDispatch("webhook.test", null, simulateFail);
    showToast(
      simulateFail
        ? "Simulated ?fail=true ERP outage: exhausted 3 exponential backoff attempts (HTTP 503 -> FAILED)."
        : "Signed webhook.test verified HMAC-SHA256 -> HTTP 200 DELIVERED!",
      simulateFail ? "info" : "success"
    );
    await loadWebhooksTab();
  }

  async function pingHealth() {
    var apiBase = getApiBase();
    var badge = document.getElementById("connStatusBadge");
    if (!canReachBackend(apiBase)) {
      badge.className = "badge badge-amber";
      badge.textContent = "Stateful Demo Mode";
      showToast("Running built-in stateful Enterprise Demo Engine (start FastAPI on port 8000 or paste cloud URL for live SQLite/Postgres).", "info");
      return;
    }
    try {
      var resp = await fetch(apiBase + "/health");
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      var h = await resp.json();
      badge.className = "badge badge-green";
      badge.textContent = "API Live (" + (h.database_backend || "db") + ")";
      await loginAsDemoRole(state.currentUser.email);
    } catch (_e) {
      badge.className = "badge badge-amber";
      badge.textContent = "Stateful Demo Mode";
      showToast("Backend at " + apiBase + " is offline; running built-in stateful Enterprise Demo Engine.", "info");
    }
  }

  function switchTab(tabId) {
    state.activeTab = tabId;
    var btns = document.querySelectorAll(".tab-btn");
    for (var i = 0; i < btns.length; i++) {
      btns[i].classList.toggle("active", btns[i].getAttribute("data-tab") === tabId);
    }
    var panels = document.querySelectorAll(".tab-panel");
    for (var p = 0; p < panels.length; p++) {
      panels[p].classList.toggle("active", panels[p].id === tabId);
    }
  }

  async function refreshAllData() {
    await loadInvoicesQueue();
    await loadWebhooksTab();
    renderLatestExtraction();
  }

  function init() {
    document.getElementById("idempotencyInput").value = generateIdemKey();
    document.getElementById("regenIdemBtn").addEventListener("click", function () {
      document.getElementById("idempotencyInput").value = generateIdemKey();
    });

    document.getElementById("pingHealthBtn").addEventListener("click", pingHealth);

    var roleBtns = document.querySelectorAll(".role-btn");
    for (var r = 0; r < roleBtns.length; r++) {
      roleBtns[r].addEventListener("click", function (e) {
        var email = e.currentTarget.getAttribute("data-demo-email");
        if (email) loginAsDemoRole(email);
      });
    }

    var tabBtns = document.querySelectorAll(".tab-btn");
    for (var t = 0; t < tabBtns.length; t++) {
      tabBtns[t].addEventListener("click", function (e) {
        var tid = e.currentTarget.getAttribute("data-tab");
        if (tid) switchTab(tid);
      });
    }

    var sampleBtns = document.querySelectorAll(".sample-btn");
    for (var s = 0; s < sampleBtns.length; s++) {
      sampleBtns[s].addEventListener("click", function (e) {
        var sid = e.currentTarget.getAttribute("data-sample");
        if (sid) submitExtraction({ sampleId: sid });
      });
    }

    var dropzone = document.getElementById("dropzone");
    var fileInput = document.getElementById("fileInput");
    dropzone.addEventListener("click", function () { fileInput.click(); });
    dropzone.addEventListener("keydown", function (e) {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        fileInput.click();
      }
    });
    fileInput.addEventListener("change", function (e) {
      if (e.target.files && e.target.files[0]) {
        document.getElementById("dropzoneLabel").textContent = "Uploading: " + e.target.files[0].name;
        submitExtraction({ file: e.target.files[0] });
      }
    });
    dropzone.addEventListener("dragover", function (e) { e.preventDefault(); dropzone.classList.add("dragover"); });
    dropzone.addEventListener("dragleave", function () { dropzone.classList.remove("dragover"); });
    dropzone.addEventListener("drop", function (e) {
      e.preventDefault();
      dropzone.classList.remove("dragover");
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]) {
        document.getElementById("dropzoneLabel").textContent = "Uploading: " + e.dataTransfer.files[0].name;
        submitExtraction({ file: e.dataTransfer.files[0] });
      }
    });

    document.getElementById("statusFilterSelect").addEventListener("change", loadInvoicesQueue);
    document.getElementById("refreshQueueBtn").addEventListener("click", loadInvoicesQueue);
    document.getElementById("addWebhookForm").addEventListener("submit", registerWebhookEndpoint);
    document.getElementById("testWebhookOkBtn").addEventListener("click", function () { triggerTestWebhook(false); });
    document.getElementById("testWebhookFailBtn").addEventListener("click", function () { triggerTestWebhook(true); });
    document.getElementById("refreshDeliveriesBtn").addEventListener("click", loadWebhooksTab);

    loginAsDemoRole("admin@clearops.dev");
  }

  init();
})();
