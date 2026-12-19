// Runs the repository's own Python checker in the browser via Pyodide and
// draws each claim's verdict as a thread to the policy sentence behind it.
//
// Safety rules this file keeps:
//  - user text only ever reaches the DOM through textContent, never innerHTML
//  - user text reaches Python as function arguments, never spliced into code
"use strict";

(() => {
  const PYODIDE_INDEX = "https://cdn.jsdelivr.net/pyodide/v0.29.3/full/";
  const PY_FILES = ["__init__.py", "text.py", "facts.py", "checker.py"];
  const CASE_FILES = [
    "01_supported", "02_unsupported", "03_in_between",
    "04_contradicts", "05_off_topic", "06_omits_required",
  ];
  const TAB_TITLES = ["supported", "not supported", "in between", "contradicts", "off topic", "leaves facts out"];
  const LABEL = {
    supported: "supported",
    partially_supported: "partial",
    contradicted: "contradicted",
    unsupported: "unsupported",
    not_a_claim: "filler",
  };
  const OVERALL = {
    grounded: "Grounded",
    grounded_but_incomplete: "True but incomplete",
    partially_grounded: "Partly grounded",
    contradicts_reference: "Contradicts policy",
    ungrounded: "Ungrounded",
    off_topic: "Off topic",
    no_claims: "Nothing to check",
  };
  const COUNT_GLYPH = { supported: "✓", partially_supported: "~", contradicted: "✕", unsupported: "?" };
  // Which verdict wins when two claims cite the same policy line.
  const RANK = { contradicted: 3, partially_supported: 2, supported: 1 };

  // Python side: one small function on top of the package. It also maps the
  // evidence text back to sentence numbers so threads know where to tie on.
  const GLUE = `
import json
from grounded import check, InputError
from grounded.text import fold, split_sentences

def run_check(reference, answer, required_json):
    try:
        required = json.loads(required_json)
        report = check(reference, answer, required)
    except (InputError, ValueError) as exc:
        return json.dumps({"error": str(exc)})
    sentences = list(dict.fromkeys(split_sentences(fold(reference))))
    position = {s: i for i, s in enumerate(sentences)}
    out = report.to_dict()
    for claim in out["claims"]:
        ev, idx = claim["evidence"], []
        if ev in position:
            idx = [position[ev]]
        elif ev:
            for i in range(len(sentences) - 1):
                if sentences[i] + " " + sentences[i + 1] == ev:
                    idx = [i, i + 1]
                    break
        claim["evidence_idx"] = idx
    out["policy_sentences"] = sentences
    return json.dumps(out)
`;

  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  };
  const SVG_NS = "http://www.w3.org/2000/svg";
  const svg = (tag, attrs) => {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, v);
    return node;
  };

  const ui = {
    board: $("board"), threads: $("threads"),
    policyView: $("policy-view"), policyEdit: $("policy-edit"),
    answerView: $("answer-view"), answerEdit: $("answer-edit"),
    answerEditBlock: $("answer-edit-block"), requiredEdit: $("required-edit"),
    editToggle: $("edit-toggle"), run: $("run"),
    caseList: $("case-list"), caseWhy: $("case-why"),
    stamp: $("stamp"), stampWord: $("stamp-word"), stampCounts: $("stamp-counts"),
    status: $("runtime-status"), dot: $("runtime-dot"),
    insEmpty: $("inspector-empty"), insBody: $("inspector-body"),
    insIndex: $("ins-index"), insVerdict: $("ins-verdict"), insClaim: $("ins-claim"),
    insEvidence: $("ins-evidence"), insEvidenceLabel: $("ins-evidence-label"), insReasons: $("ins-reasons"),
    rulerFill: $("ruler-fill"), rulerValue: $("ruler-value"), ruler: $("ruler"),
    required: $("required"), requiredList: $("required-list"),
  };

  const state = {
    cases: [],          // {name, why, reference, answer, required}
    active: 0,          // case index, or -1 for the user's own text
    input: null,        // {reference, answer, required} last checked
    result: null,
    pinned: null,       // claim shown when nothing is hovered
    hover: null,        // claim under the pointer / keyboard focus
    runPy: null,
    editing: false,
  };

  // ---------------------------------------------------------------- boot --
  function setStatus(text, kind) {
    ui.status.textContent = text;
    ui.dot.classList.toggle("is-ready", kind === "ready");
    ui.dot.classList.toggle("is-error", kind === "error");
  }

  async function fetchText(url) {
    // Revalidate so the checker files can never be a stale mix after an update.
    const res = await fetch(url, { credentials: "omit", cache: "no-cache" });
    if (!res.ok) throw new Error(`${url}: HTTP ${res.status}`);
    return res.text();
  }

  async function loadCases() {
    const policyCache = new Map();
    const cases = [];
    for (const file of CASE_FILES) {
      const data = JSON.parse(await fetchText(`cases/${file}.json`));
      const refName = String(data.reference || "");
      // Same rule as the Python loader: only plain file names inside cases/.
      if (!/^[\w.-]+$/.test(refName) || refName.startsWith(".")) throw new Error(`bad reference in ${file}`);
      if (!policyCache.has(refName)) policyCache.set(refName, await fetchText(`cases/${refName}`));
      cases.push({
        name: String(data.name || file),
        why: String(data.why || ""),
        reference: policyCache.get(refName),
        answer: String(data.answer || ""),
        required: Array.isArray(data.required) ? data.required.map(String) : [],
      });
    }
    return cases;
  }

  async function loadChecker() {
    if (typeof window.loadPyodide !== "function") throw new Error("the Python runtime did not load");
    setStatus("downloading python (~10 MB, once)…");
    const pyodide = await window.loadPyodide({ indexURL: PYODIDE_INDEX });
    setStatus("loading the checker…");
    pyodide.FS.mkdirTree("/home/pyodide/grounded");
    for (const f of PY_FILES) {
      pyodide.FS.writeFile(`/home/pyodide/grounded/${f}`, await fetchText(`grounded/${f}`));
    }
    pyodide.runPython(GLUE);
    return pyodide.globals.get("run_check");
  }

  function renderTabs() {
    ui.caseList.replaceChildren();
    CASE_FILES.forEach((file, i) => {
      const tab = el("button", "tab");
      tab.type = "button";
      tab.setAttribute("role", "tab");
      tab.setAttribute("aria-selected", String(i === state.active));
      tab.append(el("span", "tab__n", file.slice(0, 2)), el("span", "tab__t", TAB_TITLES[i]));
      tab.addEventListener("click", () => selectCase(i));
      ui.caseList.append(tab);
    });
  }

  async function boot() {
    renderTabs();
    try {
      const [cases, runPy] = await Promise.all([loadCases(), loadChecker()]);
      state.cases = cases;
      state.runPy = runPy;
      setStatus("python ready · nothing leaves this tab", "ready");
      selectCase(0);
    } catch (err) {
      setStatus("could not start", "error");
      showStamp("error", "Couldn't start", "");
      ui.insEmpty.textContent =
        `The in-browser Python runtime couldn't load (${err.message}). ` +
        "Check your connection, or run it locally: python -m grounded cases -v";
    }
  }

  // ---------------------------------------------------------------- run --
  function selectCase(i) {
    state.active = i;
    [...ui.caseList.children].forEach((t, j) => t.setAttribute("aria-selected", String(i === j)));
    const c = state.cases[i];
    if (!c) return;
    ui.caseWhy.textContent = c.why;
    setEditing(false);
    check({ reference: c.reference, answer: c.answer, required: c.required });
  }

  function check(input) {
    if (!state.runPy) return;
    state.input = input;
    let out;
    try {
      out = JSON.parse(state.runPy(input.reference, input.answer, JSON.stringify(input.required)));
    } catch (err) {
      out = { error: `checker crashed: ${err.message}` };
    }
    if (out.error) {
      showStamp("error", "Refused", "");
      clearInspector(out.error);
      return;
    }
    state.result = out;
    render(out, input);
  }

  // ------------------------------------------------------------- render --
  function showStamp(verdict, word, counts) {
    ui.stamp.dataset.verdict = verdict;
    ui.stampWord.textContent = word;
    ui.stampCounts.textContent = counts;
    ui.stamp.classList.remove("is-thump");
    void ui.stamp.offsetWidth; // restart the animation
    ui.stamp.classList.add("is-thump");
  }

  function render(out, input) {
    const claims = out.claims;

    // Policy: the verdict a line gets is the worst one among claims citing it.
    const lineVerdict = new Map();
    claims.forEach((c) => {
      if (!(c.verdict in RANK)) return;
      for (const idx of c.evidence_idx) {
        const prev = lineVerdict.get(idx);
        if (!prev || RANK[c.verdict] > RANK[prev]) lineVerdict.set(idx, c.verdict);
      }
    });

    ui.policyView.replaceChildren();
    out.policy_sentences.forEach((s, idx) => {
      const heading = s.match(/^#{1,6}\s+(.*)$/);
      if (heading && idx === 0) {
        const h = el("h3", "paper__title", heading[1]);
        h.dataset.idx = idx;
        ui.policyView.append(h);
        return;
      }
      const row = el("div", "ps");
      row.dataset.idx = idx;
      if (lineVerdict.has(idx)) row.dataset.v = lineVerdict.get(idx);
      row.append(el("span", "ps__n", String(idx).padStart(2, "0")), el("span", "ps__t", s));
      ui.policyView.append(row);
    });

    ui.answerView.replaceChildren();
    const who = el("div", "sheet__who");
    who.append(el("span", null, "assistant → customer"), el("span", null, `${claims.length} sentence${claims.length === 1 ? "" : "s"}`));
    ui.answerView.append(who);
    claims.forEach((c, i) => {
      const b = el("button", "cl");
      b.type = "button";
      b.dataset.i = i;
      b.dataset.v = c.verdict;
      b.append(el("span", "cl__text", c.claim), el("span", "cl__tag", LABEL[c.verdict]));
      const enter = () => { state.hover = i; focusClaim(i); };
      const leave = () => { state.hover = null; focusClaim(state.pinned); };
      b.addEventListener("mouseenter", enter);
      b.addEventListener("focus", enter);
      b.addEventListener("mouseleave", leave);
      b.addEventListener("blur", leave);
      b.addEventListener("click", () => { state.pinned = i; focusClaim(i); });
      ui.answerView.append(b);
    });
    if (!claims.length) ui.answerView.append(el("p", "cl", "(empty answer)"));

    const counts = Object.entries(COUNT_GLYPH)
      .filter(([k]) => out.counts[k])
      .map(([k, g]) => `${out.counts[k]} ${g}`)
      .join("   ");
    showStamp(out.verdict, OVERALL[out.verdict] || out.verdict, counts);

    renderRequired(input.required, out.missing_required);

    ui.board.classList.add("has-results");
    // Open on the claim most worth reading: the first one that isn't fine.
    const firstIssue = claims.findIndex((c) => !["supported", "not_a_claim"].includes(c.verdict));
    const firstReal = claims.findIndex((c) => c.verdict !== "not_a_claim");
    state.pinned = firstIssue >= 0 ? firstIssue : firstReal >= 0 ? firstReal : null;
    state.hover = null;

    requestAnimationFrame(() => {
      drawThreads(true);
      showInspector(state.pinned);
    });
  }

  function renderRequired(required, missing) {
    const facts = required.filter((r) => r.trim());
    ui.required.hidden = !facts.length;
    ui.requiredList.replaceChildren();
    const missingSet = new Set(missing);
    for (const f of facts) {
      ui.requiredList.append(el("li", missingSet.has(f) ? "is-missing" : "is-met", f));
    }
  }

  // ------------------------------------------------------------ threads --
  function drawThreads(animate) {
    ui.threads.replaceChildren();
    const out = state.result;
    if (!out || state.editing || window.matchMedia("(max-width: 900px)").matches) return;

    const board = ui.board.getBoundingClientRect();
    const gutter = ui.board.querySelector(".gutter").getBoundingClientRect();
    const rows = new Map([...ui.policyView.querySelectorAll(".ps")].map((r) => [Number(r.dataset.idx), r]));
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let order = 0;

    ui.answerView.querySelectorAll(".cl").forEach((btn) => {
      const i = Number(btn.dataset.i);
      const c = out.claims[i];
      if (!c || c.verdict === "not_a_claim") return;

      const b = btn.getBoundingClientRect();
      const x1 = b.left - board.left - 23.6; // centre of the claim's tie-on dot
      const y1 = b.top - board.top + 18;

      const g = svg("g", { class: "thread", "data-v": c.verdict, "data-i": i });
      let d;
      let knot = null;

      const targets = c.evidence_idx.map((k) => rows.get(k)).filter(Boolean);
      if (c.verdict === "unsupported" || !targets.length) {
        // Loose end: hangs into the gutter and stops at nothing.
        const x2 = gutter.left - board.left + gutter.width * 0.22;
        const y2 = y1 + 46;
        d = `M ${x1} ${y1} C ${x1 - 40} ${y1}, ${x2 + 30} ${y2 + 4}, ${x2} ${y2}`;
        knot = { x: x2, y: y2, kind: "loose" };
      } else {
        const first = targets[0].getBoundingClientRect();
        const last = targets[targets.length - 1].getBoundingClientRect();
        const x2 = first.right - board.left + 16; // centre of the policy line's dot
        const y2 = (first.top + last.bottom) / 2 - board.top;
        const dx = (x1 - x2) * 0.55;
        d = `M ${x2} ${y2} C ${x2 + dx} ${y2}, ${x1 - dx} ${y1}, ${x1} ${y1}`;
        if (c.verdict === "contradicted") {
          // Bezier midpoint (t = 0.5) for the cut mark.
          knot = { x: (x2 + 3 * (x2 + dx) + 3 * (x1 - dx) + x1) / 8, y: (y2 + 3 * y2 + 3 * y1 + y1) / 8, kind: "cut" };
        }
      }

      const path = svg("path", { d, class: "line" });
      g.append(path);
      const extras = [];
      if (knot && knot.kind === "cut") {
        extras.push(svg("circle", { cx: knot.x, cy: knot.y, r: 8, class: "knot" }));
        extras.push(svg("path", { d: `M ${knot.x - 3.5} ${knot.y - 3.5} L ${knot.x + 3.5} ${knot.y + 3.5} M ${knot.x + 3.5} ${knot.y - 3.5} L ${knot.x - 3.5} ${knot.y + 3.5}`, class: "x" }));
      } else if (knot) {
        extras.push(svg("circle", { cx: knot.x, cy: knot.y, r: 3.5, class: "knot" }));
        const q = svg("text", { x: knot.x - 15, y: knot.y + 4.5, class: "q" });
        q.textContent = "?";
        extras.push(q);
      }
      g.append(...extras);
      ui.threads.append(g);

      if (animate && !reduce) {
        const len = path.getTotalLength();
        const delay = 120 + order * 140;
        order += 1;
        path.style.strokeDasharray = `${len}`;
        path.style.strokeDashoffset = `${len}`;
        path.animate([{ strokeDashoffset: len }, { strokeDashoffset: 0 }], {
          duration: 650, delay, easing: "cubic-bezier(.6,0,.2,1)", fill: "forwards",
        }).finished.then(() => {
          path.style.strokeDasharray = "";
          path.style.strokeDashoffset = "";
          path.getAnimations().forEach((a) => a.cancel());
        }).catch(() => {});
        extras.forEach((x) => x.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 200, delay: delay + 600, fill: "backwards" }));
      }
    });
    focusClaim(state.hover ?? state.pinned, true);
  }

  // ---------------------------------------------------------- inspector --
  function focusClaim(i, quiet) {
    const out = state.result;
    const has = out && i != null && out.claims[i];
    ui.board.classList.toggle("is-focus", Boolean(has));
    const lit = new Set(has ? out.claims[i].evidence_idx : []);
    ui.answerView.querySelectorAll(".cl").forEach((b) => b.classList.toggle("is-lit", Number(b.dataset.i) === i));
    ui.policyView.querySelectorAll(".ps").forEach((r) => r.classList.toggle("is-lit", lit.has(Number(r.dataset.idx))));
    ui.threads.querySelectorAll(".thread").forEach((t) => t.classList.toggle("is-lit", Number(t.dataset.i) === i));
    if (!quiet) showInspector(i);
  }

  function clearInspector(message) {
    ui.insBody.hidden = true;
    ui.insEmpty.hidden = false;
    ui.insEmpty.textContent = message;
  }

  function showInspector(i) {
    const out = state.result;
    const c = out && i != null ? out.claims[i] : null;
    if (!c) return clearInspector("Hover or tap a claim to see why it got its verdict.");
    ui.insEmpty.hidden = true;
    ui.insBody.hidden = false;
    ui.insBody.dataset.v = c.verdict;
    ui.insIndex.textContent = `claim ${String(i + 1).padStart(2, "0")} of ${String(out.claims.length).padStart(2, "0")}`;
    ui.insVerdict.textContent = LABEL[c.verdict];
    ui.insClaim.textContent = c.claim;
    ui.insEvidence.textContent = c.verdict === "not_a_claim" ? "" : c.evidence || "";
    ui.insEvidenceLabel.textContent = c.verdict === "unsupported"
      ? "closest passage (too weak to count as evidence)"
      : "evidence";
    const pct = Math.round(c.coverage * 100);
    ui.rulerFill.style.width = `${pct}%`;
    ui.rulerValue.textContent = c.verdict === "not_a_claim" ? "n/a" : `${pct}%`;
    ui.rulerValue.style.left = `clamp(0%, calc(${pct}% - 1.2rem), calc(100% - 2.4rem))`;
    ui.insReasons.replaceChildren(...c.reasons.map((r) => el("li", null, r)));
  }

  // --------------------------------------------------------------- edit --
  function setEditing(on) {
    state.editing = on;
    ui.editToggle.setAttribute("aria-pressed", String(on));
    ui.editToggle.textContent = on ? "cancel" : "write your own";
    ui.policyView.hidden = on;
    ui.answerView.hidden = on;
    ui.policyEdit.hidden = !on;
    ui.answerEditBlock.hidden = !on;
    if (on && state.input) {
      ui.policyEdit.value = state.input.reference;
      ui.answerEdit.value = state.input.answer;
      ui.requiredEdit.value = state.input.required.join("\n");
      ui.answerEdit.focus();
    }
    drawThreads(false);
  }

  function runCustom() {
    if (!state.runPy) return;
    state.active = -1;
    [...ui.caseList.children].forEach((t) => t.setAttribute("aria-selected", "false"));
    ui.caseWhy.textContent = "Your own text.";
    const input = {
      reference: ui.policyEdit.value,
      answer: ui.answerEdit.value,
      required: ui.requiredEdit.value.split("\n").map((s) => s.trim()).filter(Boolean),
    };
    setEditing(false);
    check(input);
  }

  ui.editToggle.addEventListener("click", () => setEditing(!state.editing));
  ui.run.addEventListener("click", runCustom);
  for (const t of [ui.policyEdit, ui.answerEdit, ui.requiredEdit]) {
    t.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); runCustom(); }
    });
  }

  // Threads are measured from layout, so redraw whenever layout moves.
  let raf = 0;
  const redraw = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(() => drawThreads(false)); };
  new ResizeObserver(redraw).observe(ui.board);
  if (document.fonts) document.fonts.ready.then(redraw);

  boot();
})();
