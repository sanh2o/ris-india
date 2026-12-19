(() => {
  const $ = s => document.querySelector(s), cache = {}, rows = $("tbody"), esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"})[c]);
  let hits = [], shown = 0;
  const link = p => p.startsWith("PMC") ? `https://pmc.ncbi.nlm.nih.gov/articles/${p}/` : /^arxiv/i.test(p) ? `https://arxiv.org/abs/${p.slice(6)}` : "";
  const statusCell = r => r.public_status.startsWith("Automated flag for review:")
    ? `${esc(r.public_status)} <a class="d-link" href="../flagged/?open=${encodeURIComponent("ris:" + r.paper_id)}">See the flagged passage</a>`
    : esc(r.public_status);
  const tr = r => `<tr data-pid="${esc(r.paper_id)}"><td><a href="${link(r.paper_id)}">${r.title ? esc(r.title) : `<span class="dim">Title not shown here; open ${esc(r.paper_id)}</span>`}</a><div class="dim small">${esc(r.paper_id)}${r.doi ? ` · <a href="https://doi.org/${esc(r.doi)}">doi:${esc(r.doi)}</a>` : ""}</div></td><td>${esc(r.journal)}</td><td>${esc(r.field)}</td><td>${esc(r.checked)}</td><td>${statusCell(r)}</td></tr>`;
  const load = y => cache[y] ??= fetch(`data/${y}.json`).then(r => r.json());
  const matchStatus = (r, st) => !st || (st === "flagged" ? r.public_status.startsWith("Automated flag for review:") : st === "clean" ? r.public_status === "No public finding" : r.public_status.startsWith("Not screened:"));
  async function run() {
    const y = $("#y").value, fd = $("#fd").value, st = $("#st").value, q = $("#q").value.trim().toLowerCase();
    $("#count").textContent = "Loading…";
    const sets = await Promise.all((y ? [y] : window.YEARS).map(load));
    hits = sets.flat().filter(r => (!fd || r.field === fd) && matchStatus(r, st) && (!q || `${r.title} ${r.journal} ${r.paper_id} ${r.doi} ${r.public_status}`.toLowerCase().includes(q)));
    shown = 0; rows.innerHTML = ""; more();
    $("#count").textContent = `${hits.length.toLocaleString()} papers`;
  }
  function more() { rows.insertAdjacentHTML("beforeend", hits.slice(shown, shown + 200).map(tr).join("")); shown += 200; $("#more").hidden = shown >= hits.length; }
  let t; $("#q").addEventListener("input", () => { clearTimeout(t); t = setTimeout(run, 250); });
  $("#y").addEventListener("change", run); $("#fd").addEventListener("change", run); $("#st").addEventListener("change", run); $("#more").addEventListener("click", more);
  const p = new URLSearchParams(location.search);
  if (p.get("paper")) { $("#q").value = p.get("paper"); } else if (p.get("q")) { $("#q").value = p.get("q"); }
  if (p.get("status")) $("#st").value = p.get("status");
  $("#y").value = p.get("year") || (p.get("q") || p.get("status") || p.get("paper") ? "" : window.BUSIEST); run();
})();
