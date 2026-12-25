// FinPilot console. Plain JavaScript, no build step. All text is added as text nodes, never
// as HTML, so nothing printed on an invoice can run in an approver's browser.

const app = document.getElementById("app");
let me = null;
let timer = null;

// -- helpers ---------------------------------------------------------------------------

function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.className = value;
    else if (value === true) el.setAttribute(key, "");
    else if (value !== false && value != null) el.setAttribute(key, value);
  }
  el.append(...children.flat(3).filter((c) => c != null && c !== false).map((c) => (c instanceof Node ? c : String(c))));
  return el;
}

const rupees = (paise) =>
  new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" }).format(paise / 100);
const words = (text) => (text ? (text[0].toUpperCase() + text.slice(1)).replaceAll("_", " ") : "");
const when = (ms) => new Date(ms).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const duration = (ms) => (ms < 1000 ? `${Math.round(ms)} ms` : ms < 60000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms / 60000)} min`);

function toast(message) {
  const el = document.getElementById("toast");
  el.textContent = message;
  el.classList.add("show");
  setTimeout(() => el.classList.remove("show"), 4000);
}

const token = {
  get: () => { try { return sessionStorage.getItem("finpilot"); } catch { return token.kept; } },
  set: (value) => {
    token.kept = value;
    try { value ? sessionStorage.setItem("finpilot", value) : sessionStorage.removeItem("finpilot"); } catch { /* private mode */ }
  },
};

async function api(path, body) {
  const options = { headers: {} };
  if (token.get()) options.headers.Authorization = `Bearer ${token.get()}`;
  if (body instanceof FormData) Object.assign(options, { method: "POST", body });
  else if (body !== undefined) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(`/api${path}`, options);
  const data = await response.json().catch(() => ({}));
  if (response.status === 401 && me) signOut();
  if (!response.ok) {
    const detail = typeof data.detail === "string" ? data.detail : "Check the values and try again";
    throw new Error(detail);
  }
  return data;
}

async function attempt(work, success) {
  try {
    await work();
    if (success) toast(success);
  } catch (error) {
    toast(error.message);
  }
}

const STATUS = {
  completed: ["Done", "good"], waiting: ["Needs a decision", "warn"], rejected: ["Rejected", "bad"],
  failed: ["Stopped on an error", "bad"], pending: ["Queued", "idle"], running: ["Working", "idle"],
};
const tag = (text, tone) => h("span", { class: `tag ${tone}` }, text);
const status = (run) => tag(...(run.status === "completed" && run.kind === "invoice" ? ["Posted", "good"] : STATUS[run.status]));

function sheet(title, side, ...body) {
  return h("section", { class: "sheet" }, h("header", {}, h("h2", {}, title), side && h("span", { class: "muted" }, side)), ...body);
}

function table(columns, rows, empty) {
  if (!rows.length) return h("p", { class: "empty" }, empty);
  return h("div", { class: "scroll" }, h("table", {},
    h("thead", {}, h("tr", {}, columns.map(([name, num]) => h("th", { class: num ? "num" : "" }, name)))),
    h("tbody", {}, rows.map(({ cells, href }) => {
      const row = h("tr", href ? { class: "open", onclick: () => { location.hash = href; } } : {},
        cells.map((cell, i) => h("td", { class: columns[i][1] ? "num" : "" }, i === 0 && href ? h("a", { href, class: "row" }, cell) : cell)));
      return row;
    }))));
}

const head = (title, text, ...actions) =>
  h("div", { class: "head" }, h("div", {}, h("h1", {}, title), text && h("p", { class: "muted" }, text)), h("div", { class: "actions" }, actions));

// -- sign in ---------------------------------------------------------------------------

async function signIn(username, password) {
  token.set((await api("/auth/login", { username, password })).token);
  me = await api("/me");
  location.hash = me.permissions.includes("approve") ? "#/decisions" : "#/invoices";
  await draw();
}

function signOut() {
  token.set(null);
  me = null;
  draw();
}

async function door() {
  const people = await api("/demo-users").catch(() => []);
  const user = h("input", { name: "username", autocomplete: "username", required: true });
  const pass = h("input", { name: "password", type: "password", autocomplete: "current-password", required: true });
  const roles = {
    clerk: "Sends invoices in", approver: "Approves up to ₹5 lakh",
    controller: "Overrides holds", auditor: "Reads everything",
  };
  return h("div", { class: "door" }, h("div", { class: "sheet" }, h("div", { class: "body" },
    h("div", { class: "brand" }, h("img", { src: "/static/icon.svg", alt: "" }), "FinPilot"),
    people.length ? [
      h("p", {}, "This is a demo with fictional companies. Choose who to sign in as."),
      h("div", { class: "people" }, people.map((p) => h("button", { onclick: () => attempt(() => signIn(p.username, p.password)) },
        h("b", {}, p.name), h("span", {}, roles[p.role] || p.role)))),
    ] : h("form", { class: "people", onsubmit: (e) => { e.preventDefault(); attempt(() => signIn(user.value, pass.value)); } },
      h("label", {}, "Username", user), h("label", {}, "Password", pass), h("button", { class: "main" }, "Sign in")),
  )));
}

// -- lists -----------------------------------------------------------------------------

async function decisions() {
  const items = await api("/approvals");
  const mine = items.filter((a) => !a.blocked_because);
  const others = items.filter((a) => a.blocked_because);
  const MODE = { approve: ["Approval", "warn"], override: ["Hold", "bad"], fix: ["Correction", "bad"] };
  const list = (rows, empty, blocked) => table(
    [["Item"], ["Why it stopped"], ["Needs"], ["Amount", true], [blocked ? "Why not you" : "Decide by"]],
    rows.map((a) => ({
      href: `#/run/${a.run_id}`,
      cells: [a.title, a.reasons[0].replace(/^[A-Z0-9_]+: /, "") + (a.reasons.length > 1 ? ` (+${a.reasons.length - 1} more)` : ""),
        tag(...MODE[a.mode]), rupees(a.amount), blocked ? a.blocked_because : when(a.due_at)],
    })), empty);
  return [
    head("Decisions", `${mine.length} for you, ${others.length} for others`),
    sheet("For you", null, list(mine, me.permissions.includes("approve") ? "Nothing needs you right now." : "Your role does not make decisions.")),
    others.length > 0 && sheet("For others", null, list(others, "", true)),
  ];
}

async function invoices() {
  const runs = await api("/runs?kind=invoice&limit=200");
  const picker = h("input", { type: "file", accept: ".pdf,.txt,.eml", hidden: true, onchange: () => attempt(async () => {
    const form = new FormData();
    form.append("file", picker.files[0]);
    const { runs: sent } = await api("/invoices", form);
    toast(sent[0].duplicate_upload ? "This file was sent before. Opening the first copy" : "Invoice received");
    location.hash = `#/run/${sent[0].run_id}`;
  }) });
  return [
    head("Invoices", "Every invoice received, newest first",
      me.permissions.includes("submit") && [picker, h("button", { class: "main", onclick: () => picker.click() }, "Send an invoice")]),
    sheet("All invoices", `${runs.length}`, table(
      [["Vendor"], ["Invoice"], ["Findings"], ["Status"], ["Amount", true]],
      runs.map((r) => ({
        href: `#/run/${r.id}`,
        cells: [r.vendor || r.title, r.number || "Not read", r.findings.map((f) => words(f.toLowerCase())).join(", ") || h("span", { class: "tick muted" }, "All checks passed"), status(r), rupees(r.amount)],
      })), "No invoices yet. Send a PDF, a text file or an email (.eml) to start.")),
  ];
}

async function reconciliations() {
  const runs = (await api("/runs?limit=200")).filter((r) => r.kind !== "invoice");
  const start = (path, body) => attempt(async () => { location.hash = `#/run/${(await api(path, body)).run_id}`; });
  const month = h("input", { type: "month", value: "2026-10", "aria-label": "GST month" });
  return [
    head("Reconciliation", "Match the bank statement to payments, and vendor GST filings to your books",
      me.permissions.includes("reconcile") && [
        h("button", { class: "main", onclick: () => start("/reconciliations/bank", {}) }, "Reconcile bank"),
        h("span", {}, month), h("button", { onclick: () => start("/reconciliations/gstr2b", { period: month.value }) }, "Reconcile GSTR-2B")]),
    sheet("Runs", `${runs.length}`, table([["Run"], ["Status"], ["Started"], ["By"]],
      runs.map((r) => ({ href: `#/run/${r.id}`, cells: [r.title, status(r), when(r.created_at), r.created_by] })),
      "Nothing reconciled yet.")),
  ];
}

async function overview() {
  const [s, vendors] = await Promise.all([api("/reports/summary"), api("/reports/vendors")]);
  const stat = (name, value, small) => h("div", {}, h("dt", {}, name), h("dd", {}, value, small && h("small", {}, small)));
  const pct = (v) => (v == null ? "None yet" : `${Math.round(v * 100)}%`);
  const meter = (v) => { const i = h("i"); i.style.width = `${v * 100}%`; return h("div", { class: "meter", role: "img", "aria-label": pct(v) }, i); };
  return [
    head("Overview", me.entity),
    h("dl", { class: "stats" },
      stat("Posted", s.posted, rupees(s.posted_value)),
      stat("Posted without a person", pct(s.touchless_rate), "of invoices decided"),
      stat("Waiting for a decision", s.waiting, `${rupees(s.waiting_value)}, ${s.overdue_approvals} overdue`),
      stat("Rejected", s.rejected, rupees(s.rejected_value)),
      stat("Median time to post", s.median_cycle_ms == null ? "None yet" : duration(s.median_cycle_ms))),
    h("div", { class: "split" },
      sheet("What the checks found", null, table([["Finding"], ["Invoices", true], ["Amount at stake", true]],
        s.findings.map((f) => ({ cells: [words(f.code.toLowerCase()), f.count, f.impact ? rupees(f.impact) : "Not an amount"] })), "No findings yet.")),
      sheet("Payables by age", null, table([["Overdue by"], ["Amount", true]],
        Object.entries(s.payables_ageing).map(([k, v]) => ({ cells: [k, rupees(v)] })), ""))),
    sheet("Vendors that need the most attention", null, table(
      [["Vendor"], ["Invoices", true], ["Needed a person", true], ["Share"], ["Value", true]],
      vendors.map((v) => ({ cells: [v.name, v.invoices, v.exceptions, meter(v.exception_rate), rupees(v.value)] })), "No vendors yet.")),
  ];
}

async function auditLog() {
  const [events, check] = await Promise.all([api("/audit?limit=200"), api("/audit/verify")]);
  return [
    head("Audit trail", "Each entry is sealed with the hash of the one before it"),
    h("p", { class: check.ok ? "note" : "note bad" }, check.ok
      ? `Chain intact: ${check.events} entries checked. Latest seal ${check.head.slice(0, 16)}`
      : `Chain broken at entry ${check.broken_at}. Someone changed the records outside FinPilot.`),
    h("br"),
    sheet("Latest entries", null, table([["No.", true], ["When"], ["Who"], ["What"], ["Detail"], ["Seal"]],
      events.map((e) => ({ cells: [e.seq, h("span", { class: "nowrap" }, when(e.at)), e.actor, e.action, h("span", { class: "muted wrap" }, brief(e.detail)), h("code", {}, e.hash.slice(0, 8))] })), "No entries yet.")),
  ];
}

const brief = (detail) => Object.entries(detail)
  .filter(([k, v]) => v !== "" && v != null && !["digest", "sha256", "policy_hash"].includes(k) && !(typeof v === "object" && !Object.keys(v).length))
  .map(([k, v]) => `${words(k).toLowerCase()}: ${typeof v === "object" ? JSON.stringify(v) : v}`).join(", ").slice(0, 220);

// -- one run ---------------------------------------------------------------------------

function decisionPanel(run) {
  const approval = run.approvals.find((a) => a.status === "open");
  if (!approval) return null;
  const comment = h("textarea", { rows: 2, placeholder: approval.mode === "override" ? "Say what you checked, and how" : "Optional when approving, required when rejecting" });
  const send = (decision, done) => () => attempt(async () => {
    await api(`/approvals/${approval.id}/decision`, { decision, comment: comment.value });
    await draw();
  }, done);
  const TITLE = { approve: "Approve this?", override: "On hold. Override it?", fix: "This has to be corrected first" };
  const need = approval.mode === "fix" ? "Nobody can approve it as it stands"
    : `Needs ${approval.required_count} ${approval.required_role}${approval.required_count > 1 ? "s" : ""}, ${approval.votes.length} so far`;
  const section = sheet(TITLE[approval.mode], need, h("div", { class: "body" },
    h("ul", { class: "reasons" }, approval.reasons.map((r) => h("li", {}, r.replace(/^[A-Z0-9_]+: /, "")))),
    approval.votes.map((v) => h("p", { class: "note" }, `${v.username} approved. ${v.comment}`)),
    approval.blocked_because ? h("p", { class: "note" }, `You cannot decide this: ${approval.blocked_because.toLowerCase()}.`) : [
      h("label", {}, "Comment", comment),
      h("div", { class: "actions" },
        approval.mode !== "fix" && h("button", { class: "main", onclick: send("approve", "Approved") }, approval.mode === "override" ? "Override and approve" : "Approve"),
        h("button", { class: "stop", onclick: send("reject", "Rejected") }, "Reject"))]));
  section.classList.add("decide");
  return section;
}

function tieOut(run) {
  const { invoice, purchase_order: po, receipts = [], bill_lines: lines = [] } = run.state;
  if (!invoice?.lines?.length || !lines.length) return null;
  const mark = (ok, text) => h("span", { class: ok ? "tick" : "ring" }, text);
  return sheet("Order, receipt and invoice", po ? `${po.number}, ${po.status}` : "No purchase order", table(
    [["Item"], ["Ordered", true], ["Received", true], ["Billed before", true], ["This invoice", true], ["PO price", true], ["Billed price", true]],
    lines.map((line) => {
      const order = po?.lines.find((p) => p.line === line.po_line);
      const got = receipts.flatMap((r) => r.lines).filter((l) => l.po_line === line.po_line).reduce((n, l) => n + Number(l.accepted_quantity), 0);
      const fits = order && Number(line.billed_before) + Number(line.quantity) <= Math.min(got, Number(order.quantity));
      const flagged = Object.values(run.state.findings || {}).flat().some((f) => f.code === "PRICE_VARIANCE" && f.evidence.po_line === line.po_line);
      return { cells: [line.description, order ? Number(order.quantity) : "None", order ? got : "None", order ? Number(line.billed_before) : "None",
        mark(fits, Number(line.quantity)), order ? rupees(order.unit_price) : "None", mark(order && !flagged, rupees(line.unit_price))] };
    }), ""));
}

function investigation(run) {
  const note = run.state.investigation;
  if (!note) return null;
  const by = note.method === "llm" ? "Written by AI, figures checked against the records" : "Written from the standard playbook";
  return sheet("What the investigator found", by, h("div", { class: "body" },
    h("p", {}, h("b", {}, note.root_cause), ". ", note.summary),
    note.evidence.length > 0 && h("ul", { class: "reasons" }, note.evidence.map((e) => h("li", {}, e))),
    h("p", { class: "note" }, "Suggested next step: ", h("b", {}, words(note.recommended_action).toLowerCase()), ". This is advice; the decision is yours."),
    note.vendor_message && h("details", {}, h("summary", {}, "Draft email to the vendor"), h("br"), h("pre", {}, note.vendor_message))));
}

function corrections(run) {
  if (run.kind !== "invoice" || run.status !== "waiting" || !me.permissions.some((p) => p === "submit" || p === "approve")) return null;
  const inv = run.state.invoice;
  const names = { number: "Invoice number", invoice_date: "Invoice date", po_number: "PO number", supplier_gstin: "Supplier GSTIN", buyer_gstin: "Buyer GSTIN", total: "Total (₹)" };
  const original = (k) => (k === "total" ? (inv.total == null ? "" : (inv.total / 100).toFixed(2)) : inv[k] || "");
  const inputs = Object.fromEntries(Object.keys(names).map((k) => [k, h("input", { value: original(k), type: k === "invoice_date" ? "date" : "text" })]));
  const go = () => attempt(async () => {
    const changed = Object.fromEntries(Object.entries(inputs).filter(([k, el]) => el.value !== original(k)).map(([k, el]) => [k, el.value]));
    await api(`/runs/${run.id}/recheck`, { corrections: changed });
    setTimeout(draw, 600);
  }, "Checking again");
  return sheet("Correct or recheck", null, h("div", { class: "body" },
    h("p", { class: "muted" }, "Fix a misread field, or run the checks again after goods arrive. Whoever corrects an invoice cannot also approve it."),
    h("div", { class: "fields" }, Object.entries(names).map(([k, label]) => h("label", {}, label, inputs[k]))),
    h("button", { onclick: go }, "Check again")));
}

function trace(run) {
  return sheet("What happened", null, h("ol", { class: "trace" }, run.steps.map((s) => h("li", {},
    h("span", { class: `mark ${s.status === "ok" ? "" : "bad"}` }, s.status === "ok" ? "✓" : "!"),
    h("div", {}, h("b", {}, s.step), " ", h("span", { class: "muted" }, s.agent === s.step ? "" : s.agent, s.attempt > 1 ? `, attempt ${s.attempt}` : "", s.epoch > 1 ? `, check ${s.epoch}` : ""), h("p", {}, s.summary)),
    h("span", { class: "muted num" }, duration(s.duration_ms)))),
    run.steps.length === 0 && h("li", {}, h("span"), "Waiting for a worker")));
}

function bankResult({ matches, exceptions }) {
  if (!matches) return null;
  return [
    sheet("Exceptions", `${exceptions.length}`, table([["What"], ["Detail"], ["Amount", true]],
      exceptions.map((e) => ({ cells: [words(e.code.toLowerCase()), e.message, rupees(e.amount)] })), "Everything on the statement is explained.")),
    sheet("Matches", `${matches.length}`, table([["Bank entry"], ["Payments"], ["Matched on"], ["Amount", true]],
      matches.map((m) => ({ cells: [m.narration, m.payment_ids.join(", "), h("span", { class: m.review ? "" : "tick" }, words(m.rule)), rupees(m.amount)] })), "No matches.")),
  ];
}

function gstResult(result) {
  if (!result) return null;
  const STATE = { matched: ["Matched", "good"], missing_in_2b: ["Not filed by vendor", "bad"], tax_differs: ["Tax differs", "warn"], missing_in_books: ["Not in our books", "warn"] };
  const stat = (name, value) => h("div", {}, h("dt", {}, name), h("dd", {}, rupees(value)));
  return [
    h("dl", { class: "stats" }, stat("Credit in our books", result.booked_credit), stat("Supported by filings", result.supported_credit), stat("At risk", result.credit_at_risk), stat("Filed but not booked", result.unbooked_credit)),
    sheet("Invoice by invoice", null, table([["Vendor"], ["Invoice"], ["Result"], ["Tax in books", true], ["Tax filed", true]],
      result.rows.map((r) => ({ cells: [r.vendor, r.number, tag(...STATE[r.status]), rupees(r.book_tax), rupees(r.filed_tax)] })), "")),
  ];
}

async function runPage(id) {
  const run = await api(`/runs/${id}`);
  const inv = run.state.invoice;
  const retry = () => attempt(async () => { await api(`/runs/${id}/retry`, {}); setTimeout(draw, 600); }, "Trying again");
  const facts = inv && [`Invoice ${run.number || "number not read"}`, inv.invoice_date, inv.po_number, rupees(run.amount)].filter(Boolean).join(", ");
  if (["pending", "running"].includes(run.status)) timer = setTimeout(draw, 1500);
  return [
    head(run.vendor || run.title, facts || `Started ${when(run.created_at)} by ${run.created_by}`, status(run)),
    run.status === "failed" && h("div", { class: "note bad" }, h("p", {}, run.error), h("button", { onclick: retry }, "Try again")),
    run.status === "failed" && h("br"),
    decisionPanel(run),
    run.kind === "invoice"
      ? [tieOut(run), h("div", { class: "split" }, h("div", {}, investigation(run), corrections(run),
        run.state.text && sheet("Document as received", run.title, h("div", { class: "body" }, h("pre", {}, run.state.text)))), h("div", {}, trace(run)))]
      : [gstResult(run.state.gstr2b), bankResult(run.state), trace(run)],
  ];
}

// -- shell -----------------------------------------------------------------------------

const PAGES = [["decisions", "Decisions", decisions, "view"], ["invoices", "Invoices", invoices, "view"], ["reconciliation", "Reconciliation", reconciliations, "view"], ["overview", "Overview", overview, "view"], ["audit", "Audit trail", auditLog, "audit"]];
let drawing = 0;

async function draw() {
  clearTimeout(timer);
  const turn = ++drawing;
  if (!me && token.get()) me = await api("/me").catch(() => { token.set(null); return null; });
  if (!me) { app.replaceChildren(await door()); return; }
  const [, page, id] = location.hash.split("/");
  const current = PAGES.find(([key]) => key === page) || PAGES[0];
  let content;
  let waiting = 0;
  try {
    waiting = (await api("/approvals")).filter((a) => !a.blocked_because).length;
    content = page === "run" ? await runPage(id) : await current[2]();
  } catch (error) {
    content = [head("This page did not load", error.message)];
  }
  if (turn !== drawing || !me) return; // a newer page was opened meanwhile
  app.replaceChildren(h("div", { class: "shell" },
    h("nav", { class: "nav", "aria-label": "Main" },
      h("div", { class: "brand" }, h("img", { src: "/static/icon.svg", alt: "" }), "FinPilot"),
      PAGES.filter(([, , , permission]) => me.permissions.includes(permission)).map(([key, name]) =>
        h("a", { href: `#/${key}`, "aria-current": page !== "run" && current[0] === key ? "page" : null }, name, key === "decisions" && waiting > 0 && h("span", { class: "count" }, waiting))),
      me.assistant_url && h("a", { href: me.assistant_url, target: "_blank", rel: "noopener" }, "Contracts"),
      h("div", { class: "who" }, h("b", {}, me.name), h("div", { class: "muted" }, words(me.role)), h("button", { class: "link", onclick: signOut }, "Sign out"))),
    h("main", {}, content.flat(3).filter(Boolean))));
}

window.addEventListener("hashchange", () => { window.scrollTo(0, 0); draw(); });
draw();
