"use strict";

const files = document.querySelector("#files");
const sourceList = document.querySelector("#source-list");
const form = document.querySelector("#ask");
const question = document.querySelector("#question");
const send = document.querySelector("#send");
const thread = document.querySelector("#thread");
const status = document.querySelector("#status");
const clear = document.querySelector("#clear");
const overviewExample = document.querySelector("#overview-example");
function enableOverviewExample() {
  if (!overviewExample) return;
  document.querySelector("#answer-scope").textContent =
    "Ask a specific fact or request an overview of one text-based PDF. " +
    "The local model quotes the source and page. It does not generate a general summary.";
  overviewExample.hidden = false;
  overviewExample.addEventListener("click", () => {
    if (active) return;
    question.value = "What is in this PDF file?";
    question.focus();
    update();
  });
}

const MiB = 1024 ** 2;
const maxTurns = 12;
let allowPdf = false;
let active = null;

function append(parent, tag, text, cls) {
  const item = document.createElement(tag);
  if (text !== undefined) item.textContent = text;
  if (cls) item.className = cls;
  parent.append(item);
  return item;
}

function validSources(sources) {
  const pdfs = sources.filter(file => /\.pdf$/i.test(file.name)).length;
  return sources.length > 0 && sources.length <= 8 &&
    (!pdfs || (allowPdf && pdfs === sources.length && pdfs <= 2)) &&
    sources.every(file => /\.(txt|md|markdown|csv|pdf)$/i.test(file.name) &&
      file.size > 0 && file.size <= 2 * MiB) &&
    sources.reduce((n, f) => n + f.size, 0) <= 4 * MiB;
}

function update() {
  const ready = validSources([...files.files]);
  send.disabled = active !== null || !ready || !question.value.trim() ||
    thread.children.length >= maxTurns;
  files.disabled = active !== null;
  question.disabled = active !== null;
  if (overviewExample) overviewExample.disabled = active !== null;
}

function reset() {
  active?.abort();
  active = null;
  sourceList.replaceChildren();
  thread.replaceChildren();
  for (const file of files.files) append(sourceList, "li", file.name);
  status.textContent = !files.files.length ? "Choose source files before asking."
    : validSources([...files.files]) ? "Ready. Ask a question about the selected documents."
      : "Check the selected formats and file sizes.";
  update();
}

function citation(c, sources) {
  const src = sources[c?.source_slot - 1];
  if (!src || c.filename !== src.name || typeof c.quote !== "string" || !c.quote ||
      !/^[a-f0-9]{64}$/.test(c.sha256) || typeof c.evidence_id !== "string") return null;
  const loc = c.location;
  const positive = n => Number.isSafeInteger(n) && n > 0;
  if (c.schema === "noticebridge-pdf-line-citation-v1" && loc?.kind === "pdf_text_line" &&
      positive(loc.page) && positive(loc.line)) {
    return [`${src.name}, page ${loc.page}, extracted line ${loc.line}`, c.quote, c.sha256, c.evidence_id];
  }
  if (c.schema !== "noticebridge-lexical-citation-v1" || !positive(loc?.start_line) ||
      !positive(loc.end_line) || loc.end_line < loc.start_line) return null;
  const lines = loc.end_line === loc.start_line ? `line ${loc.start_line}`
    : `lines ${loc.start_line}–${loc.end_line}`;
  return [`${src.name}, ${lines}`, c.quote, c.sha256, c.evidence_id];
}

function show(parent, result, sources) {
  const lexical = result?.schema === "noticebridge-lexical-evidence-v1";
  const explicit = result?.schema === "noticebridge-explicit-closing-time-v1";
  const trained = result?.schema === "noticebridge-trained-pdf-evidence-v1";
  if ((!lexical && !explicit && !trained) || !Array.isArray(result.citations) ||
      result.citations.length > 8) return false;
  const citations = result.citations.map(c => citation(c, sources));
  if (citations.some(c => !c)) return false;

  if (result.status === "abstain" && citations.length === 0) {
    append(parent, "h3", "No supported answer");
    append(parent, "p", result.reason === "pdf_text_incomplete"
      ? "The PDF text was incomplete. This preview cannot read scanned or unavailable pages."
      : result.reason === "source_marked_inactive"
        ? "A selected file marks itself withdrawn, superseded or cancelled. This preview cannot choose the current notice."
        : result.reason === "overview_requires_one_pdf"
        ? "Select one PDF for a document overview."
        : result.reason === "overview_unavailable"
          ? "This preview does not have the trained document overview enabled."
          : "The selected files do not provide a supported answer for this query.");
    return true;
  }
  if (!citations.length) return false;
  if (lexical && result.status === "excerpts") {
    append(parent, "h3", "Matching excerpts");
    append(parent, "p", "Related wording is not proof of an answer. Check the source and context.");
  } else if (trained && result.status === "overview") {
    if (citations.length > 3 || !Array.isArray(result.answers) ||
        result.answers.length !== citations.length ||
        result.answers.some((answer, i) => typeof answer !== "string" ||
          !answer.trim() || !citations[i][1].includes(answer))) return false;
    append(parent, "h3", "Document overview: quoted passages");
    const bullets = append(parent, "ul");
    for (const answer of result.answers) append(bullets, "li", answer);
    append(parent, "p", "These are model-selected passages, not a complete summary.");
  } else if (trained && result.status === "answer") {
    if (citations.length !== 1 || !Array.isArray(result.answers) ||
        result.answers.length !== 1 || typeof result.answers[0] !== "string" ||
        !result.answers[0].trim() || !citations[0][1].includes(result.answers[0])) return false;
    append(parent, "h3", "Excerpt selected by the local model");
    append(parent, "p", result.answers[0]);
    append(parent, "p", "Verify the quoted source. This is not authority or applicability verification.");
  } else if (trained && result.status === "possible_conflict" && citations.length === 2) {
    append(parent, "h3", "Possible disagreement between sources");
    append(parent, "p", "No single answer selected. Inspect both passages.");
  } else if (explicit && result.status === "conflicting_excerpts" && citations.length >= 2) {
    append(parent, "h3", "The sources disagree");
    append(parent, "p", result.reason === "different_explicit_closing_dates"
      ? "The passages give different closing dates even though the clock time matches."
      : "No closing time selected. Inspect both cited passages.");
  } else if (explicit && result.status === "explicit_excerpt") {
    const { clock, zone_as_printed: zone } = result.reported_time ?? {};
    if (!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(clock) ||
        (zone !== null && !/^(IST|GMT|UTC)$/.test(zone))) return false;
    append(parent, "h3", "Closing time stated in the selected files");
    append(parent, "p", `${clock}${zone ? " " + zone : " (time zone not stated)"}`);
    if (result.reason === "clock_only_missing_date") {
      append(parent, "p", "The clock times match, but at least one passage gives no closing date.");
    }
    append(parent, "p", "This does not establish the issuing authority or who the time applies to.");
  } else return false;

  for (const [title, quote, hash, id] of citations) {
    const details = append(parent, "details");
    details.open = true;
    append(details, "summary", title);
    append(details, "blockquote", quote);
    append(details, "small", `Source fingerprint: ${hash}. Evidence ID: ${id}.`);
  }
  return true;
}

clear.addEventListener("click", () => {
  files.value = "";
  question.value = "";
  reset();
  files.focus();
});
files.addEventListener("change", reset);
question.addEventListener("input", update);

form.addEventListener("submit", async event => {
  event.preventDefault();
  if (send.disabled || active) return;
  const selected = [...files.files];
  const value = question.value.trim();
  const controller = new AbortController();
  const deadline = setTimeout(() => controller.abort(), 45000);
  active = controller;
  const turn = append(thread, "li");
  append(turn, "p", value, "question");
  const answer = append(turn, "div", undefined, "result");
  question.value = "";
  status.textContent = "Inspecting the selected source files.";
  update();
  const payload = new FormData();
  payload.set("question", value);
  for (const file of selected) payload.append("files", file);
  let failed = false;
  let rejectedStatus = 0;
  try {
    const response = await fetch("/api/experimental/document-chat", {
      method: "POST", body: payload, credentials: "omit", cache: "no-store",
      redirect: "error", signal: controller.signal,
    });
    if (active !== controller) return;
    if (!response.ok) {
      rejectedStatus = response.status;
      throw new Error("Request failed");
    }
    const result = await response.json();
    if (active !== controller) return;
    if (controller.signal.aborted || !show(answer, result, selected)) {
      throw new Error("No valid response");
    }
  } catch {
    if (active === controller) {
      failed = true;
      question.value = value;
      answer.replaceChildren();
      append(answer, "h3", "Could not inspect these documents");
      const pdf = selected.some(file => /\.pdf$/i.test(file.name));
      const detail = controller.signal.aborted
        ? "The preview timed out while inspecting the selected files."
        : rejectedStatus === 422 && pdf
          ? "Check that the PDF opens without a password, has selectable text, and is no more than 12 pages and 2 MiB."
          : rejectedStatus === 413
            ? "The selected files exceed the preview's upload limit."
            : rejectedStatus === 503
              ? "The local file reader could not finish. Try again with one small document."
              : "The preview did not return usable evidence. No answer was shown.";
      append(answer, "p", detail);
    }
  } finally {
    clearTimeout(deadline);
    if (active === controller) {
      active = null;
      status.textContent = thread.children.length >= maxTurns
        ? "Session limit reached. Clear the conversation to ask more."
        : failed ? "Your question is ready to retry."
          : "Done. Ask another question or inspect the evidence.";
      update();
      if (!question.disabled) question.focus();
    }
  }
});

fetch("/experimental/document-chat/config", {cache:"no-store", credentials:"omit", redirect:"error"})
  .then(r => r.ok ? r.json() : null)
  .then(config => {
    if (config?.trusted_pdf_preview !== true) return;
    allowPdf = true;
    if (config.trained_overview === true) enableOverviewExample();
    files.accept += ",.pdf";
    document.querySelector("#formats").textContent +=
      " Trusted PDF preview is enabled: one or two PDFs, without mixing formats.";
    update();
  }).catch(() => {});
reset();
