#!/bin/bash
# Offline tests for the left list /ulmo keeps, as board-index.html draws it.
# The functions are lifted out of the page and run in node, as
# board-index.test.sh does, so the assertions read the shipped source.
# Run: bash board-todo-band.test.sh
set -uo pipefail

PAGE="$(cd "$(dirname "$0")" && pwd)/board-index.html"

node - "$PAGE" <<'JS'
const fs = require("fs");
const page = fs.readFileSync(process.argv[2], "utf8");
const start = page.indexOf("const TODO_GROUPS = [");
const end = page.indexOf("// Both outlive the poll's wholesale re-render", start);
if (start === -1 || end === -1) {
  console.log("  FAIL · the list's functions were not found in the page");
  process.exit(1);
}
const esc = (s) =>
  String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const document = { activeElement: null }; // read by todoFocus
const { todoShown, todoListHtml, todoDetailHtml, todoIdle, todoFocus, todoSide, todoKinds, todoWaitFilters } = eval(
  `(() => { ${page.slice(start, end)}; return { todoShown, todoListHtml, todoDetailHtml, todoIdle, todoFocus, todoSide, todoKinds, todoWaitFilters }; })()`);

const NOW = Date.parse("2026-12-28T12:00:00Z");
let failed = 0;
function check(name, expected, actual) {
  const ok = JSON.stringify(expected) === JSON.stringify(actual);
  if (!ok) failed += 1;
  console.log(ok ? `  ok  · ${name}` : `  FAIL · ${name} — expected ${JSON.stringify(expected)} got ${JSON.stringify(actual)}`);
}
const item = (number, changes) => ({
  number, group: "half", category: "personal", title: `t${number}`, why: "w", next: "n", size: "小", ball: "你",
  maybe_done: false, blocks: false, at: "2026-12-25T12:00:00Z", refs: ["git:r#b"], ...changes });
const list = (items, changes) => ({
  id: "todo-personal", channel: "todo", category: "personal", updated: "2026-12-28T11:00:00Z",
  items, done: [], stale: [], merged: {}, notes: [], pulls: { at: "", unread: [] }, ...changes });
const html = (lists, picked, open) => todoListHtml(lists, picked, new Set(open), NOW);
const count = (text, part) => text.split(part).length - 1;

const eleven = Array.from({ length: 11 }, (_, n) => item(n + 1));
check("half-done shows eight and folds the rest", 8, todoShown([list(eleven)]).length);
check("the fold tells how many and names them", true,
  html([list(eleven)]).includes('<summary>還有 3 件</summary><div>9 t9</div><div>10 t10</div><div>11 t11</div>'));
check("a group within its limit has no fold", false, html([list(eleven.slice(0, 8))]).includes("還有"));
const seven = Array.from({ length: 7 }, (_, n) => item(n + 1, { group: "next" }));
check("could-come-next shows five", 5, todoShown([list(seven)]).length);

const two = [list([item(2, { group: "wait" }), item(3, { size: "大" })]),
  list([item(1, { category: "work" }), item(4, { size: "大", blocks: true })], { category: "work" })];
check("two files join into one order", [4, 1, 3, 2], todoShown(two).map((i) => i.number));
check("each file's own time is told", 1, count(html(two), " · 工作 "));

const waits = [list([item(1, { group: "wait", ball: "別人", blocks: true }), item(2, { group: "wait", size: "大" })])];
check("who waits on the reader comes first", [2, 1], todoShown(waits).map((i) => i.number));

const empty = html([list([])]);
check("an empty list says so and heads no group", [true, 0],
  [empty.includes("目前沒有在處理的事。"), count(empty, 'class="tdgrp"')]);

const picked = html([list([item(1), item(2)])], 2);
check("only the picked item is pressed and carries its detail", [1, 1, true],
  [count(picked, 'aria-pressed="true"'), count(picked, 'class="tdet"'), picked.indexOf("t2</h3>") > picked.indexOf('data-number="2"')]);

const idle = [list([item(5, { group: "stale" })], { stale: ["r · old"], merged: { "h/a": 2 } }), list([], { category: "work", merged: { "h/b": 1 } })];
check("long-idle items and branches are counted together, out of the groups", [true, 0, true],
  [html(idle).includes("放很久了 2 件"), todoShown(idle).length, html(idle).includes("目前沒有在處理的事。")]);
check("the fold's open state survives a redraw", [false, true],
  [html(idle).includes("<details class=\"tdnote\" id=\"todostale\" open>"),
    html(idle, null, ["todostale"]).includes("<details class=\"tdnote\" id=\"todostale\" open>")]);
check("landed branches are told repo by repo", [true, true],
  [html(idle).includes("3 條已合併的分支"), html(idle).includes("<div>h/a：2 條</div><div>h/b：1 條</div>")]);

const done = html([list([], { done: [
  { number: 1, title: "older", why: "x", at: "2026-12-26T00:00:00Z" },
  { number: 2, title: "newer", why: "PR 合併", at: "2026-12-27T00:00:00Z" }] })]);
check("done runs newest first with its reason", [true, true],
  [done.indexOf("newer") < done.indexOf("older"), done.includes("PR 合併")]);

const at = "2026-12-28T11:30:00Z";
const asked = html([list([], { pulls: { at, unread: ["GitHub"] } }), list([], { category: "work" })]);
check("when the pull requests were read, and which were not", [true, true],
  [/PR 更新：自己的 12\/2\d \d\d:30 · 工作 —</.test(asked), asked.includes("讀不到的 PR：GitHub")]);
check("a list no forge was read for says nothing of them", false, html([list([])]).includes("PR"));
check("a pull request is named as a source", true,
  todoDetailHtml(item(1, { refs: ["pr:h/r#1", "mr:h/r!2"] }), NOW).includes("PR h/r#1、PR h/r!2"));

const work = (tickets) => html([list([]), list([], { category: "work", tickets })]);
check("when Jira was read, and what was not", [true, true],
  [/Jira 更新：工作 12\/2\d \d\d:30</.test(work({ at, unread: [] })), work({ at: "", unread: ["全部"] }).includes("讀不到的 Jira 單：全部")]);
check("a list no ticket was read for says nothing of Jira", false, work({ at: "", unread: [] }).includes("Jira"));
check("a ticket is named as a source", true, todoDetailHtml(item(1, { refs: ["jira:AB-1"] }), NOW).includes("Jira AB-1"));

const ticketed = html([list([item(1, { statuses: { "jira:AB-1": "In <b>Review" } })])], 1);
check("a ticket's key and status stand in the row and in the detail", [2, 0],
  [count(ticketed, "<span>AB-1 In &lt;b&gt;Review</span>"), count(ticketed, "<b>Review")]);

const link = (url) => todoDetailHtml(item(1, { statuses: { "jira:AB-1": "To Do" }, urls: { "jira:AB-1": url } }), NOW);
check("a ticket's key in the detail opens its page", true,
  link("https://j.example/browse/AB-1").includes('<span><a href="https://j.example/browse/AB-1" target="_blank" rel="noopener">AB-1</a> To Do</span>'));
check("only a web address becomes a link", [0, 0, 0], ["javascript:alert(1)", "", " https://x"].map((u) => count(link(u), "<a ")));
check("a quote in an address cannot leave the attribute", 0, count(link('https://x/"onmouseover="a'), '"onmouseover'));
const rowed = html([list([item(1, { statuses: { "jira:AB-1": "To Do" }, urls: { "jira:AB-1": "https://j.example/browse/AB-1" } })])], 1);
check("the row stays a button with no link inside, its detail has one", [1, false],
  [count(rowed, "<a "), /<button[^>]*>(?:(?!<\/button>).)*<a /s.test(rowed)]);

const many = (statuses) => Object.fromEntries(statuses.map((s, n) => [`jira:AB-${n + 1}`, s]));
const rowOf = (statuses) => /<span class="tdmeta">.*?<\/button>/s.exec(html([list([item(1, { statuses })])], 1))[0];
const four = many(["QA", "QA", "Review", "QA"]);
check("a row with more than three tickets counts them by status", [true, true, false],
  [rowOf(four).includes("<span>QA × 3</span>"), rowOf(four).includes("<span>Review × 1</span>"), rowOf(four).includes("AB-1")]);
check("a row with three tickets still names each", true, rowOf(many(["QA", "QA", "QA"])).includes("<span>AB-3 QA</span>"));
check("the detail names every ticket however many", [4, false],
  [count(todoDetailHtml(item(1, { statuses: four }), NOW), "<span>AB-"), todoDetailHtml(item(1, { statuses: four }), NOW).includes("×")]);
check("what is not a ticket is never counted", true, rowOf({ ...four, "chore:x": "due" }).includes("<span>雜事 due</span>"));
check("the side column stays between its floor and what leaves the cards room", [256, 500, 803, 256],
  [[10, 1200], [500, 1200], [5000, 1200], [500, 500]].map(([px, whole]) => todoSide(px, whole)));

const held = (number, statuses) => item(number, { group: "wait", statuses: Object.fromEntries(statuses.map((s, n) => [`jira:W${number}-${n}`, s])) });
const waiting = [list([held(1, ["4. DEV QA"]), held(2, ["In Review"]), held(3, ["-1. Design To Do", "3. In Review"]), held(4, []), held(5, ["Odd"])])];
const tabs = (text) => [...text.matchAll(/class="tdf" data-filter="([^"]*)" aria-pressed="(\w+)">[^<]*<b>(\d+)</g)].map((m) => `${m[1]} ${m[3]}${m[2] === "true" ? "*" : ""}`);
const filtered = (chosen, filters) => todoListHtml(waiting, null, new Set(), NOW, filters, chosen);
const numbers = (text) => [...text.matchAll(/class="tditem" data-number="(\d+)"/g)].map((m) => Number(m[1])).sort();
check("the waiting group offers a chip per kind, counted", ["全部 5*", "測試驗收 1", "審查中 2", "未開工 1", "其他 2"], tabs(filtered()));
check("a chosen chip shows only its kind, and the group still tells its total", [[2, 3], true],
  [numbers(filtered("審查中")), filtered("審查中").includes("<span>在等</span><span>5</span>")]);
check("what no list names falls under the rest", [4, 5], numbers(filtered("其他")));
check("a chosen kind with nothing left falls back to all", [1, 2, 3, 4, 5], numbers(filtered("沒這類")));
check("the detail follows what is on show", [4, 5], todoShown(waiting, NOW, undefined, "其他").map((i) => i.number).sort());
check("one kind alone draws no chips", [], tabs(html([list([held(1, ["4. DEV QA"]), held(2, ["Staging"])])])));
const own = todoWaitFilters([{ label: "等我", statuses: ["odd"] }]);
check("the machine's own settings replace the kinds, whatever the case or number", [["全部 5*", "等我 1", "其他 4"], ["等我"]],
  [tabs(filtered("全部", own)), todoKinds(held(9, ["7. ODD"]), own)]);
check("settings not of the shape are refused", [null, null, null, null],
  [{}, [{ label: "x" }], [{ label: "全部", statuses: [] }], [{ label: 1, statuses: [] }]].map(todoWaitFilters));
check("an empty or repeated label is refused", [null, null],
  [[{ label: "", statuses: [] }], [{ label: "a", statuses: [] }, { label: "a", statuses: [] }]].map(todoWaitFilters));
check("a label from the file is escaped", [false, true], ((t) => [t.includes("<i>"), t.includes("&lt;i&gt;")])(filtered("全部", [{ label: "<i>", statuses: ["DEV QA"] }])));
check("a refused file is told", true, todoListHtml(waiting, null, new Set(), NOW, undefined, undefined, true).includes("wait-filters.json 格式不對"));

const teams = (held) => html([list([]), list([], { category: "work", teams: held })]);
check("when Teams was read, and what was not", [true, true, false],
  [/Teams 更新：工作 12\/2\d \d\d:30</.test(teams({ at, unread: [] })), teams({ at: "", unread: ["2 則"] }).includes("讀不到的 Teams 訊息：2 則"),
    teams({ at: "", unread: [] }).includes("Teams")]);
const uri = "teams:///chats/19:abc@thread.v2/messages/";
const heard = html([list([item(1, { refs: [`${uri}1`], statuses: { [`${uri}1`]: "Ann · <b>Care", [`${uri}2`]: "Ann · <b>Care" } })])], 1);
check("who wrote and where is told once in the row and once in the detail, never the address", [2, 0, 0],
  [count(heard, "<span>Teams Ann · &lt;b&gt;Care</span>"), count(heard, "<b>Care"), count(heard, "19:abc")]);

const dated = (due, changes) => item(1, { dues: { "jira:AB-1": due }, ...changes });
const today = new Date(NOW);
const inDays = (n) => {
  const d = new Date(today.getFullYear(), today.getMonth(), today.getDate() + n);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};
const dueTold = (due) => /<span class="tdmeta"><span( class="due")?>([^<]*)</.exec(html([list([dated(due)])]))?.slice(1) ?? [];
check("a date is told as it nears, comes and passes", [[null, "2027/3/1 到期"], ["due", "今天到期"], ["due", "已過期 3 天"], ["due", "已過期 1,000 天"]],
  ["2027-03-01", inDays(0), inDays(-3), inDays(-1000)].map((d) => { const [mark, told] = dueTold(d); return [mark ? "due" : null, told]; }));
check("a week off is marked, eight days are not", [true, false], [inDays(7), inDays(8)].map((d) => Boolean(dueTold(d)[0])));
check("the earliest of several dates is told", true, html([list([item(1, { dues: { a: inDays(5), b: inDays(-2) } })])]).includes("已過期 2 天"));
const released = (days, changes) => html([list([item(1, { releases: { a: inDays(days) }, ...changes })])]);
check("a release is told as it nears, comes and passes", [true, true, true],
  [released(0).includes('class="due">今天 release<'), released(-3).includes('class="due">release 已過 3 天<'), / release</.test(released(20))]);
check("the earlier of a due date and a release is told, the due date on a tie", [true, true, true],
  [released(2, { dues: { b: inDays(-1) } }).includes("已過期 1 天"), released(-1, { dues: { b: inDays(2) } }).includes("release 已過 1 天"),
    released(0, { dues: { b: inDays(0) } }).includes("今天到期")]);
const sprinting = html([list([item(1, { sprints: { a: "2027-01-23", b: "2027-01-09" } })])]);
check("a sprint tells its end, unmarked", [true, false], [/<span>sprint 到 (2027\/)?1\/9</.test(sprinting), sprinting.includes('class="due"')]);
check("a release sorts as a due date does and a sprint does not", [3, 2, 1],
  todoShown([list([item(1, { size: "大", sprints: { a: inDays(1) } }), item(2), item(3, { size: "大", releases: { a: inDays(2) } })])], NOW).map((i) => i.number));
const due = [list([item(1, { blocks: true }), item(2, { dues: { a: inDays(8) } }), item(3, { size: "大", dues: { a: inDays(6) } })]),
  list([item(4, { size: "大", dues: { a: inDays(-1) } })], { category: "work" })];
check("past and near dates come first in their group", [4, 3, 1, 2], todoShown(due, NOW).map((i) => i.number));
const chore = html([list([item(1, { refs: ["chore:清<快取"], statuses: { "chore:清<快取": "距上次 34 天" } })])], 1);
check("a chore tells how long ago in its row and is named as a source", [2, true],
  [count(chore, "<span>雜事 距上次 34 天</span>"), chore.includes("雜事 清&lt;快取")]);

const { pulls, ...older } = list([item(1)]);
check("a list written before pull requests were read still draws", true, html([older]).includes("t1"));
const channelStamp = eval(page.match(/const channelStamp = ([^;]+);/)[1]);
check("the page redraws when the timer has been, and not otherwise", [true, false],
  [{ refreshed: "a" }, {}].map((c) => channelStamp(list([], c)) !== channelStamp(list([]))));

const bad = "<img src=x onerror=alert(1)>";
const hostile = item(1, { title: bad, why: bad, next: bad, refs: [`git:${bad}`] });
const drawn = html([list([hostile], { notes: [bad], stale: [bad], done: [{ number: 2, title: bad, why: bad, at: "" }] })], 1);
check("source text never becomes markup", 0, count(drawn, "<img"));

const sources = todoDetailHtml(item(1, { refs: ["git:r#b", "worklog:2026-12-28T00:00:00Z/a", "git:r#c", "git:r#d"] }), NOW);
check("three sources are named and the rest counted", [true, true, false],
  [sources.includes("git r#b、worklog 12/2"), sources.includes("另 1 筆"), sources.includes("git r#d")]);
check("no item draws no detail", "", todoDetailHtml(undefined, NOW));
check("idle time reads in days", ["今天", "3 天", "1,204 天"],
  [NOW - 3600e3, NOW - 3 * 864e5, NOW - 1204 * 864e5].map((t) => todoIdle(new Date(t).toISOString(), NOW)));

const focus = (held, inside = true) => {
  document.activeElement = held;
  return todoFocus({ contains: () => inside });
};
const summary = { dataset: {}, closest: () => ({ id: "todostale" }) };
check("the keyboard's place is found again after a redraw", ['button.tditem[data-number="6"]', "#todostale > summary", "", ""],
  [focus({ dataset: { number: "6" } }), focus(summary), focus({ dataset: {}, closest: () => null }), focus(summary, false)]);

console.log(failed ? `${failed} failed` : "all passed");
process.exit(failed ? 1 : 0);
JS
