(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
  const num = (v) => (typeof v === "number" ? v.toLocaleString() : esc(String(v).replace("T", " ").replace(/:\d\dZ$/, " UTC")));
  const CHECKS = {
    number_mismatch: "Abstract and results disagree (AI)", retracted_reference: "Cites a paper already retracted", count_percent: "Percentage does not match its count",
    ratio_interval: "Ratio outside its own interval", stats_recompute: "P-value does not match its test", tortured_phrases: "Garbled technical terms", text_overlap: "Long shared text", seeded_random: "Column equals a random-number sequence", seeded_random_files: "Data file column equals a random-number sequence",
  };
  const COLS = [["degree", "Severity"], ["issues", "Issue"], ["places", "Where in the paper"], ["field", "Field"], ["published", "Published"], ["outcome", "Outcome"], ["notice_year", "Notice year"]];
  const load = (f) => fetch(f).then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); });

  load("summary.json").then((m) => {
    for (const el of document.querySelectorAll("[data-v]")) el.textContent = num(m[el.dataset.v]);
    const flagged = new Map(m.checks.map((c) => [c.name, c.flagged]));
    $("checks").innerHTML = Object.entries(CHECKS).sort((a, b) => (flagged.get(b[0]) || 0) - (flagged.get(a[0]) || 0)).map(([k, t]) => `<tr><td>${t}</td><td>${num(flagged.get(k) || 0)}</td></tr>`).join("");
    $("severity").innerHTML = m.own_degrees.map(([k, n]) => `<tr><td class="d-${esc(k.split(" ")[0])}">${n ? `<a href="flagged/?degree=${encodeURIComponent(k)}">${esc(k)}</a>` : esc(k)}</td><td>${num(n)}</td></tr>`).join("");
  });

  let opened = false;
  const toggle = (open) => {
    $("others").hidden = !open;
    $("show-others").setAttribute("aria-expanded", open);
    $("show-others").firstChild.textContent = open ? "Hide issues found by others (" : "Show issues found by others (";
    if (open && !opened) { opened = true; notices(); }
  };
  $("show-others").addEventListener("click", () => toggle($("others").hidden));
  const notices = () => load("notices.json").then(({ lists, rows }) => {
    const text = (r, i) => { const k = COLS[i][0], v = r[i]; return Array.isArray(v) ? v.map((x) => lists[k][x]).join(", ") : lists[k] ? lists[k][v] : v || ""; };
    const order = ["Low", "Moderate", "High", "Very high"];
    const pick = {};
    let sort = 6, desc = true, shown = 100, hits = rows;
    $("filters").innerHTML = COLS.map(([k, t], i) => {
      const n = new Map();
      for (const r of rows) for (const v of [].concat(r[i])) n.set(v, (n.get(v) || 0) + 1);
      const opts = [...n].filter(([v]) => lists[k] || v).sort((a, b) => (lists[k] ? b[1] - a[1] : b[0] - a[0]));
      return `<label>${t}<select data-i="${i}"><option value="">All</option>${opts.map(([v, c]) => `<option value="${v}">${esc(lists[k] ? lists[k][v] : v)} (${num(c)})</option>`).join("")}</select></label>`;
    }).join("");
    const draw = () => {
      $("heads").innerHTML = COLS.map(([, t], i) => `<th scope="col"${i === sort ? ` aria-sort="${desc ? "descending" : "ascending"}"` : ""}><button type="button" data-i="${i}">${t} ${i === sort ? (desc ? "▼" : "▲") : ""}</button></th>`).join("");
      $("rows").innerHTML = hits.slice(0, shown).map((r) => `<tr>${COLS.map((c, i) => `<td${i ? "" : ` class="d-${text(r, 0).split(" ")[0]}"`}>${esc(text(r, i))}</td>`).join("")}</tr>`).join("");
      $("count").textContent = hits.length === rows.length ? `${num(rows.length)} notices` : `${num(hits.length)} of ${num(rows.length)} notices`;
      $("more").hidden = shown >= hits.length;
    };
    const update = () => {
      const on = Object.entries(pick);
      hits = rows.filter((r) => on.every(([i, v]) => [].concat(r[i]).includes(v)));
      const key = (r) => (sort === 0 ? order.indexOf(text(r, 0)) : text(r, sort));
      hits = hits.map((r) => [key(r), r]).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0) * (desc ? -1 : 1)).map(([, r]) => r);
      shown = 100;
      draw();
    };
    $("filters").addEventListener("change", (e) => { const { i } = e.target.dataset; if (e.target.value === "") delete pick[i]; else pick[i] = Number(e.target.value); update(); });
    $("heads").addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return; const i = Number(b.dataset.i); desc = i === sort ? !desc : [0, 4, 6].includes(i); sort = i; update(); $("heads").querySelector(`[data-i="${i}"]`).focus(); });
    $("more").addEventListener("click", () => { shown += 100; draw(); });
    update();
  }).catch(() => { $("count").textContent = "The table could not load. Reload to try again."; });
})();
