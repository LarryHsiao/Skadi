#!/bin/bash
# Offline tests for the sweep tiles in board-index.html: lifts sweepRunsHtml()
# out of the page and runs it in node, so the shipped source is what is tested.
# Run: bash board-sweeprun-band.test.sh
set -uo pipefail

PAGE="$(cd "$(dirname "$0")" && pwd)/board-index.html"
node - "$PAGE" <<'JS'
const fs = require("fs");
const page = fs.readFileSync(process.argv[2], "utf8");
const start = page.indexOf("function sweepRunState(");
const end = page.indexOf("function renderSweepRuns(", start);
if (start === -1 || end === -1) { console.log("FAIL · functions not found in page"); process.exit(1); }
// The page's own esc, not a copy: a copy that escaped more once hid a real gap.
const escSource = page.match(/const esc = \(s\) =>[\s\S]*?\);\n/);
if (!escSource) { console.log("FAIL · esc not found in page"); process.exit(1); }
const esc = eval(escSource[0] + "esc;");
const render = eval(page.slice(start, end) + "\nsweepRunsHtml;");

const NOW = 1000000;
const run = (over) => Object.assign({ name: "durin", scope: "skadi", session: "aaaa1111",
  state: "running", verdict: null, detail: null, dry_run: false,
  frames: [{ name: "durin" }], started: NOW - 60, updated: NOW - 8 }, over);
let fail = 0;
const check = (name, ok) => { console.log((ok ? "  ok  · " : "  FAIL · ") + name); if (!ok) fail++; };

check("no runs draws the placeholder", render([], NOW).includes("No sweeps in the last 24h"));
check("a fresh run reads RUNNING", render([run()], NOW).includes(">RUNNING<"));
check("a silent run reads LOST", render([run({ updated: NOW - 1801 })], NOW).includes(">LOST<"));
check("a waiting run reads WAITING YOU", render([run({ state: "waiting", updated: NOW - 3600 })], NOW).includes(">WAITING YOU<"));
check("a day-old wait reads LOST", render([run({ state: "waiting", updated: NOW - 90000 })], NOW).includes(">LOST<"));
check("a done run shows its verdict", render([run({ state: "done", verdict: "error" })], NOW).includes(">ERROR<"));
check("a done run without verdict reads DONE", render([run({ state: "done" })], NOW).includes(">DONE<"));
check("a finished run older than a day is hidden", render([run({ state: "done", updated: NOW - 90000 })], NOW).includes("No sweeps"));
check("two runs of one kind draw two tiles", (render([run(), run({ session: "bbbb2222" })], NOW).match(/class="swt /g) || []).length === 2);
check("a nested run shows its stage path", render([run({ name: "anduin", frames: [{ name: "anduin" }, { name: "aule" }] })], NOW).includes("anduin › aule"));
check("a waiting run says waiting, not running", render([run({ state: "waiting" })], NOW).includes("waiting 8s"));
check("a dry run is not named twice", (render([run({ dry_run: true, detail: "dry run: quiet" })], NOW).match(/>dry run: quiet</g) || []).length === 1);
check("a dry run says so", render([run({ dry_run: true })], NOW).includes("dry run"));
check("text from a run is escaped", render([run({ scope: "<b>" })], NOW).includes("&lt;b&gt;"));
check("a quote cannot leave a title attribute", !render([run({ detail: 'x" onmouseover="y' })], NOW).includes('x" onmouseover'));
const poll = page.slice(page.indexOf("async function poll()"), page.indexOf("async function updateService("));
check("the tiles redraw on every poll, so silence can turn them LOST",
  poll.indexOf("renderSweepRuns(") > poll.indexOf("render();\n          }"));
check("a long-dead open run is hidden", render([run({ updated: NOW - 3 * 86400 })], NOW).includes("No sweeps"));
process.exit(fail ? 1 : 0);
JS
