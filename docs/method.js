(() => {
  "use strict";
  const CHECKS = {
    stats_recompute: ["Test results", "A p-value that the printed t, F, χ², r or z cannot give, across the 0.05 line"],
    count_percent: ["Counts and percentages", "A percentage that does not match its count, and that no other total could explain"],
    ratio_interval: ["Ratios and intervals", "An odds, risk or hazard ratio outside its own confidence interval, or a p-value that contradicts it"],
    retracted_reference: ["Retracted references", "A cited paper that had been retracted more than a year before, with no mention of it"],
    tortured_phrases: ["Garbled terms", "Two or more odd synonyms for standard terms, such as “profound learning” for deep learning"],
    seeded_random: ["Random-number match", "A table column that equals a standard random sequence from R, Python, NumPy or MATLAB, in a paper that mentions no simulation"],
    seeded_random_files: ["Random-number match in data files", "The same match in the paper's supplementary spreadsheets, Word tables, CSV and PDF files (second pass)"],
    text_overlap: ["Shared text", "300 or more words, in long runs, identical to another paper in the corpus"],
    number_mismatch: ["Abstract against results (AI)", "The same quantity given two different values in the abstract and the body"],
  };
  const LOOKS = [
    ["holds", "Holds", "The printed numbers or words do conflict as described"],
    ["explained", "Explained", "The paper itself gives an ordinary reason"],
    ["misread", "Misread", "The software misread the text"],
    ["unclear", "Unclear", "Not enough context, or the reason given could not be found in the paper"],
    ["waiting", "Waiting", "Not looked at yet"],
  ];
  const LEVELS = {
    "Very high": "Retracted for problems in the content, with many types or places named. For our flags: confirmed by an outside expert, in many places.",
    High: "Retracted for problems in the content, with a few types or places named.",
    Moderate: "Retracted for one reason, or an expression of concern about several. For our flags: content problems in two or more places, not yet confirmed.",
    Low: "One problem, a correction, or an issue with references or process only.",
  };
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
  const num = (v) => (typeof v === "number" ? v.toLocaleString() : esc(String(v).replace("T", " ").replace(/:\d\dZ$/, " UTC")));
  fetch("summary.json").then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); }).then((m) => {
    for (const el of document.querySelectorAll("[data-v]")) el.textContent = num(m[el.dataset.v]);
    const share = ([a, b]) => `${num(a)} of ${num(b)} (${(100 * a / b).toFixed(a ? 0 : 1)}%)`;
    document.getElementById("t-checks").innerHTML = Object.entries(CHECKS).map(([k, [name, what]]) => {
      const v = m.validation[k] || {}, c = m.checks.find((x) => x.name === k) || { checked: 0, flagged: 0 };
      const planted = Object.entries(v.planted || {}).map(([t, x]) => `${esc(t)}: ${share(x)}`).join("<br>") || "Exact lookup, no planted test";
      return `<tr><td><b>${name}</b></td><td>${what}</td><td>${planted}</td><td>${v.correct ? share(v.correct) : "Not tested"}</td><td class="num">${num(c.checked)}</td><td class="num">${num(c.flagged)}</td></tr>`;
    }).join("");
    document.getElementById("t-looks").innerHTML = LOOKS.map(([k, name, what]) => `<tr><td><b>${name}</b></td><td>${what}</td><td class="num">${num(m.second_look[k] || 0)}</td></tr>`).join("");
    document.getElementById("t-issues").innerHTML = m.issues.map(([k, g, n]) => `<tr><td>${esc(k)}</td><td>${esc(g)}</td><td class="num">${num(n)}</td></tr>`).join("");
    document.getElementById("t-ladder").innerHTML = m.ladder.map((l) => `<tr><td class="num">${esc(l.level)}</td><td class="num">${esc(l.pass || "")}</td><td><b>${esc(l.name)}</b></td><td>${esc(l.who)}</td><td>${esc(l.cost)}</td><td class="num">${l.built ? num(l.papers) : "Not built yet"}</td></tr>`).join("");
    const own = new Map(m.own_degrees);
    document.getElementById("t-severity").innerHTML = m.degrees.map(([name, floor, n], i) => {
      const top = i ? m.degrees[i - 1][1] - 1 : 6;
      return `<tr><td class="d-${esc(name.split(" ")[0])}">${esc(name)}</td><td>${floor === top ? floor : `${floor} to ${top}`}</td><td>${LEVELS[name]}</td><td class="num">${num(own.get(name) || 0)}</td><td class="num">${num(n)}</td></tr>`;
    }).join("");
    if (location.hash) document.querySelector(location.hash)?.scrollIntoView();
  }).catch(() => {
    for (const el of document.querySelectorAll("[data-v]")) el.textContent = "(count unavailable)";
  });
})();
