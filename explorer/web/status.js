(function () {
  "use strict";

  const GATES = [
    ["G0", "Setup: skeleton, S1–S9 guards, draft sampling plan, RW baseline"],
    ["G1", "Detectors: >=3 T1 detectors validated (CARD.md) & thresholds frozen"],
    ["G2", "Local pilot: 1 Tier A + 1 Tier B + 1 C1 (~500 biomedical papers each)"],
    ["G3", "Integrity Explorer: local live + L0–L3 drill-down + >=100k rows <1s"],
    ["G4", "Scale: all tiers & field profiles scheduled; cost/1k papers measured"],
    ["G5", "Public Explorer: S9 cleared + 4 weeks green guards -> weekly Pages"],
    ["G6", "Disclosure: private disclosures sent, 60-day clock active"],
    ["G7", "Explainer: optional aggregate-only method video (no named cases)"],
  ];

  const S_RULES = [
    ["S1", "Unit is paper or figure, never person (no author sorts/aggregates publicly)"],
    ["S2", "Describe observable evidence, never intent"],
    ["S3", "No unconfirmed item public (candidates as anonymous counts only)"],
    ["S4", "Human-signed approval file required for DISCLOSED_PRIVATE / PUBLIC"],
    ["S5", "Agents never contact anyone or post anywhere (outbox is drafts-only)"],
    ["S6", "Institution rates require n >= 200, 95% CIs, comparator, alphabetical order"],
    ["S7", "Every public claim links to detector version, threshold, evidence, source"],
    ["S8", "Corrections come first (pending correction blocks every push)"],
    ["S9", "Legal gate: independent advice on BNS s.356 recorded before public items"],
  ];

  const state = {
    tab: "telemetry",
    baseline: null,
    pulse: null,
  };

  function esc(v) {
    return String(v == null ? "" : v)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function readUrlState() {
    const sp = new URLSearchParams(window.location.search);
    if (sp.get("tab")) state.tab = sp.get("tab");
  }

  function writeUrlState() {
    const sp = new URLSearchParams();
    sp.set("tab", state.tab);
    const next = `${window.location.pathname}?${sp.toString()}`;
    window.history.replaceState(null, "", next);
  }

  function switchTab(tabId) {
    state.tab = tabId;
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tabId);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${tabId}`);
    });
    writeUrlState();
    if ((tabId === "baseline" || tabId === "sampling") && !state.baseline) loadBaseline();
  }

  function renderPulse(p) {
    state.pulse = p;
    const gov = p.governance || {};
    const f = p.funnel || {};
    const th = p.throughput || {};
    const b = p.budget || {};

    document.getElementById("last-updated").textContent = `Updated: ${p.generated_utc || "—"}`;
    const legalBadge = document.getElementById("legal-badge");
    legalBadge.textContent = `S9 LEGAL: ${gov.legal_gate_s9 || "PENDING"}`;
    legalBadge.className = `badge ${gov.legal_gate_s9 === "CLEARED" ? "badge-ok" : "badge-warn"}`;

    document.getElementById("strip-gate").textContent = p.gate || "G0";
    document.getElementById("strip-throughput").textContent = `${th.screened_1h || 0} / ${th.screened_24h || 0}`;
    document.getElementById("strip-batch").textContent = p.active_batch
      ? `${p.active_batch.tier} · ${p.active_batch.institution_name} (${p.active_batch.processed}/${p.active_batch.total_target})`
      : `Idle · ${p.gate} (${gov.institutions_total || 50} insts queued)`;
    document.getElementById("strip-errors").textContent = String(th.errors_24h || 0);
    document.getElementById("strip-budget").textContent = `$${Number(b.spent_usd || 0).toFixed(4)} / $${Number(b.cap_usd || 10).toFixed(2)}`;
    document.getElementById("strip-disk").textContent = `${p.disk_free_gb ?? "—"} GB (floor ${p.disk_floor_gb || 100})`;
    const guardsEl = document.getElementById("strip-guards");
    guardsEl.textContent = gov.guards_ok ? "PASS (9/9)" : `FAIL (${(gov.guard_violations || []).length})`;
    guardsEl.style.color = gov.guards_ok ? "var(--sage)" : "var(--terra)";

    const funnelItems = [
      ["Sampled", f.sampled || 0, false],
      ["Screened", f.screened || 0, false],
      ["No Signal", f.no_signal || 0, true],
      ["Candidates", f.candidates || 0, false],
      ["Dismissed", f.dismissed || 0, false],
      ["Confirmed", f.confirmed || 0, false],
      ["Disclosed (60d)", f.disclosed || 0, false],
      ["Public", f.public || 0, false],
      ["Resolved", f.resolved || 0, false],
      ["Not Screened", f.not_screened || 0, false],
    ];
    document.getElementById("funnel-steps").innerHTML = funnelItems
      .map(
        ([lbl, val, hi]) =>
          `<div class="f-step${hi ? " highlight" : ""}"><div class="lbl">${esc(lbl)}</div><div class="num">${Number(val).toLocaleString()}</div></div>`
      )
      .join("");

    // Live Event Feed
    const evs = p.recent_events || [];
    document.getElementById("events-count").textContent = `${evs.length} recent`;
    document.getElementById("event-feed").innerHTML = evs.length
      ? evs
          .map(
            (ev) => `<div class="ev-item ${ev.level === "error" ? "error" : ""}">
              <div class="ev-meta"><span><strong>${esc(ev.event_type)}</strong> ${ev.batch_label ? `· ${esc(ev.batch_label)}` : ""}</span><span>${esc(ev.ts)}</span></div>
              <div>${esc(ev.detail)}</div>
            </div>`
          )
          .join("")
      : '<div class="muted">No events recorded yet.</div>';

    // Gate Roadmap
    document.getElementById("gate-pill").textContent = `Current: ${p.gate}`;
    document.getElementById("gate-roadmap").innerHTML = GATES.map(
      ([code, desc]) =>
        `<div class="gate-row ${code === p.gate ? "current" : ""}"><span><strong>${esc(code)}</strong> · ${esc(desc)}</span><span class="mono">${code === p.gate ? "ACTIVE" : ""}</span></div>`
    ).join("");

    // Gate G1 Validation Pools
    const pools = (p.rw_summary && p.rw_summary.validation_family_sizes) || {};
    document.getElementById("validation-pools").innerHTML = Object.entries(pools)
      .map(([k, v]) => `<div class="kv-box"><div class="k">${esc(k)}</div><div class="v">${Number(v).toLocaleString()}</div></div>`)
      .join("") || '<div class="muted">Baseline not loaded.</div>';

    // State breakdown
    const stMap = p.counts_by_state || {};
    document.getElementById("state-breakdown").innerHTML = Object.keys(stMap).length
      ? Object.entries(stMap)
          .map(([k, v]) => `<div class="kv-box"><div class="k">${esc(k)}</div><div class="v">${Number(v).toLocaleString()}</div></div>`)
          .join("")
      : '<div class="muted">No papers sampled yet (awaiting Gate G1 detector validation & sampling freeze).</div>';

    // Safeguards & Human Queue tab
    document.getElementById("safeguards-list").innerHTML =
      S_RULES.map(
        ([id, txt]) =>
          `<div class="gate-row"><span><strong>${esc(id)}</strong> · ${esc(txt)}</span><span class="badge ${
            id === "S9" && gov.legal_gate_s9 !== "CLEARED" ? "badge-warn" : gov.guards_ok ? "badge-ok" : "badge-bad"
          }">${id === "S9" ? esc(gov.legal_gate_s9) : gov.guards_ok ? "PASS" : "CHECK"}</span></div>`
      ).join("") +
      `<div class="kv-grid" style="margin-top:12px;">
        <div class="kv-box"><div class="k">Approvals (approvals/)</div><div class="v">${gov.approvals_count || 0}</div></div>
        <div class="kv-box"><div class="k">Outbox Drafts</div><div class="v">${gov.outbox_drafts_count || 0}</div></div>
        <div class="kv-box"><div class="k">Pending Corrections (S8)</div><div class="v">${gov.pending_corrections || 0}</div></div>
        <div class="kv-box"><div class="k">OpenAlex IDs Resolved</div><div class="v">${gov.institutions_openalex_resolved || 0}/${gov.institutions_total || 50}</div></div>
      </div>`;

    document.getElementById("human-queue").innerHTML = [
      ["Legal gate (S9)", `Status: ${gov.legal_gate_s9} — record BNS s.356 advice in main/DECISIONS.md before any public item.`],
      ["Sampling plan freeze", `Status: ${gov.tiers_status || "draft"} — approve Tier B cutoff, NIRF edition, C2 set, and 3 Gate G2 pilot institutions in preregistration/sampling_plan.md.`],
      ["OpenAlex API key", `${gov.institutions_openalex_resolved || 0}/${gov.institutions_total || 50} resolved — supply OPENALEX_API_KEY for the remaining institutions.`],
      ["FrontDoor topic & licences", "Confirm future public FrontDoor category and MIT / CC-BY-4.0 licences in main/DECISIONS.md."],
    ]
      .map(([k, v]) => `<div class="finding-card"><strong>${esc(k)}</strong><div class="muted">${esc(v)}</div></div>`)
      .join("");
  }

  function renderMatrix(obj, cols) {
    const keys = Object.keys(obj || {});
    if (!keys.length) return '<div class="muted">No data</div>';
    let maxVal = 1;
    for (const r of keys) for (const c of cols) maxVal = Math.max(maxVal, Number((obj[r] || {})[c] || 0));
    const hdr = `<tr><th>Row</th>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr>`;
    const body = keys
      .map((r) => {
        const tds = cols
          .map((c) => {
            const v = Number((obj[r] || {})[c] || 0);
            const alpha = v > 0 ? Math.min(0.42, 0.06 + 0.36 * (v / maxVal)) : 0;
            const bg = v > 0 ? `style="background:rgba(26,107,109,${alpha.toFixed(2)})"` : "";
            return `<td class="heat-cell" ${bg}>${v.toLocaleString()}</td>`;
          })
          .join("");
        return `<tr><td class="mono">${esc(r)}</td>${tds}</tr>`;
      })
      .join("");
    return `<table><thead>${hdr}</thead><tbody>${body}</tbody></table>`;
  }

  async function loadBaseline() {
    const res = await fetch("api/baseline");
    const data = await res.json();
    state.baseline = data;
    const rw = data.retraction_watch_baseline || {};
    if (rw.caveat) document.getElementById("rw-caveat").textContent = rw.caveat;

    document.getElementById("rw-kpis").innerHTML = [
      ["Global RW Records", (rw.total_global_records || 0).toLocaleString()],
      ["India-Affiliated Records", `${(rw.total_india_records || 0).toLocaleString()} (${rw.india_share_pct || 0}%)`],
      ["Snapshot SHA-256", `${String(rw.source_sha256 || "").slice(0, 12)}…`],
    ]
      .map(([k, v]) => `<div class="card"><div class="k muted">${esc(k)}</div><div class="mono" style="font-size:1.3rem;font-weight:700;">${esc(v)}</div></div>`)
      .join("");

    const kvTable = (map) =>
      `<table><thead><tr><th>Category</th><th>Count</th></tr></thead><tbody>${Object.entries(map || {})
        .map(([k, v]) => `<tr><td class="mono">${esc(k)}</td><td class="heat-cell">${Number(v).toLocaleString()}</td></tr>`)
        .join("")}</tbody></table>`;

    document.getElementById("rw-nature-table").innerHTML = kvTable(rw.by_retraction_nature);
    document.getElementById("rw-tier-table").innerHTML = kvTable(rw.by_tier_bucket);

    const fields = ["biomedical_life_sciences", "clinical_pharmacy", "chemistry_materials", "physics_engineering", "computer_science", "psych_social_econ_mgmt", "mathematics_theory", "other_unmapped"];
    const reasons = ["image_duplication_or_manipulation", "data_or_statistical_concern", "text_or_article_duplication", "paper_mill_or_peer_review_concern", "authorship_or_affiliation_concern", "ethics_or_methodology_other"];
    document.getElementById("rw-tier-field-matrix").innerHTML = renderMatrix(rw.tier_x_field_profile, fields);
    document.getElementById("rw-field-reason-matrix").innerHTML = renderMatrix(rw.field_profile_x_reason_category, reasons);

    renderInstitutions();
  }

  function renderInstitutions() {
    if (!state.baseline) return;
    const q = (document.getElementById("inst-q").value || "").trim().toLowerCase();
    const tier = document.getElementById("inst-tier").value;
    const list = (state.baseline.institutions_alphabetical || []).filter((r) => {
      if (tier && r.tier !== tier) return false;
      if (q && !`${r.display_name} ${r.ror_id} ${r.domain} ${r.openalex_id}`.toLowerCase().includes(q)) return false;
      return true;
    });
    document.getElementById("inst-count").textContent = `${list.length} institutions (alphabetical)`;
    document.getElementById("inst-tbody").innerHTML = list
      .map(
        (r) => `<tr>
          <td><strong>${esc(r.display_name)}</strong></td>
          <td class="mono">${esc(r.tier)}</td>
          <td>${esc(r.group)}</td>
          <td class="mono">${esc(r.founded_or_deemed_year)}</td>
          <td class="mono">${esc(r.ror_id)}</td>
          <td class="mono">${esc(r.openalex_id)}</td>
          <td class="mono">${esc(r.domain || "—")}</td>
          <td class="mono">${r.sampled}</td>
          <td class="mono">${r.n_screened}</td>
          <td>${r.rate == null ? `<span class="badge badge-warn">${esc(r.rate_suppressed_reason)}</span>` : `<span class="mono">${(r.rate * 100).toFixed(2)}%</span>`}</td>
        </tr>`
      )
      .join("");
  }

  function connectSSE() {
    const dot = document.getElementById("sse-dot");
    const lbl = document.getElementById("sse-label");
    if (typeof EventSource === "undefined") {
      lbl.textContent = "Polling (10s)";
      setInterval(() => fetch("api/pulse").then((r) => r.json()).then(renderPulse), 10000);
      return;
    }
    const es = new EventSource("api/stream");
    es.addEventListener("pulse", (ev) => {
      dot.className = "pulse-dot live";
      lbl.textContent = "Live SSE connected (3s)";
      renderPulse(JSON.parse(ev.data));
    });
    es.onerror = () => {
      dot.className = "pulse-dot err";
      lbl.textContent = "Reconnecting stream…";
    };
  }

  function bindUI() {
    document.querySelectorAll(".tab-btn").forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.tab)));
    document.getElementById("inst-q").addEventListener("input", renderInstitutions);
    document.getElementById("inst-tier").addEventListener("change", renderInstitutions);
  }

  readUrlState();
  bindUI();
  switchTab(state.tab);
  fetch("api/pulse").then((r) => r.json()).then(renderPulse).catch(() => {});
  loadBaseline().catch(() => {});
  connectSSE();
})();
