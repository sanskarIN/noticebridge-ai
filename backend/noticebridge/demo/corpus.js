"use strict";

const form = document.querySelector("#search");
const sourceInput = document.querySelector("#files");
const questionInput = document.querySelector("#question");
const button = form.querySelector("button");
const status = document.querySelector("#status");
const results = document.querySelector("#results");
const limits = { count: 8, fileBytes: 2 * 1024 * 1024, totalBytes: 4 * 1024 * 1024 };
const emptyMessage = "No evidence found in the selected files.";
const badMessage = "Search failed. Check the file types and sizes, then try again.";
let pending = false;

function announce(message) {
  status.textContent = message;
}

function locationLabel(location) {
  if (!location || !Number.isSafeInteger(location.start_line) ||
      !Number.isSafeInteger(location.end_line) ||
      location.start_line < 1 || location.end_line < location.start_line) {
    return null;
  }
  const first = location.start_line;
  const last = location.end_line;
  const lines = first === last ? `line ${first}` : `lines ${first}–${last}`;
  if (location.kind === "lines") return lines;
  if (location.kind === "csv_record" && Number.isSafeInteger(location.record) && location.record > 0) {
    return `CSV record ${location.record}, ${lines}`;
  }
  return null;
}

function evidenceItem(citation) {
  if (!citation || citation.schema !== "noticebridge-lexical-citation-v1" ||
      typeof citation.quote !== "string" || !citation.quote ||
      typeof citation.filename !== "string" || !citation.filename ||
      !Number.isSafeInteger(citation.source_slot) ||
      citation.source_slot < 1 || citation.source_slot > limits.count ||
      typeof citation.sha256 !== "string" || !/^[0-9a-f]{64}$/.test(citation.sha256) ||
      typeof citation.evidence_id !== "string" || !citation.evidence_id) {
    return null;
  }
  const location = locationLabel(citation.location);
  if (!location) return null;

  const item = document.createElement("li");
  const source = document.createElement("strong");
  source.textContent = `${citation.filename} · source ${citation.source_slot}, ${location}`;
  const quote = document.createElement("blockquote");
  quote.textContent = citation.quote;
  const details = document.createElement("details");
  const summary = document.createElement("summary");
  summary.textContent = "Source identity";
  const identity = document.createElement("p");
  identity.textContent = `SHA-256: ${citation.sha256}. Evidence ID: ${citation.evidence_id}.`;
  details.append(summary, identity);
  item.append(source, quote, details);
  return item;
}

function show(result) {
  if (!result || result.schema !== "noticebridge-lexical-evidence-v1" ||
      !Array.isArray(result.citations) || result.citations.length > 8) return false;
  if (result.status === "abstain" && result.citations.length === 0) {
    announce(emptyMessage);
    return true;
  }
  if (result.status !== "excerpts" || !result.citations.length) return false;
  const items = result.citations.map(evidenceItem);
  if (items.some((item) => !item)) return false;
  results.replaceChildren(...items);
  announce(`${items.length} matching source ${items.length === 1 ? "excerpt" : "excerpts"}. ` +
    "Check the sources; this does not resolve conflicting dates or claims.");
  return true;
}

function resetResults() {
  results.replaceChildren();
  announce("Ready to search the selected files.");
}
sourceInput.addEventListener("change", resetResults);
questionInput.addEventListener("input", resetResults);
form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (pending) return;
  results.replaceChildren();
  const files = Array.from(sourceInput.files);
  const question = questionInput.value.trim();
  if (!question || files.length < 1 || files.length > limits.count ||
      files.some((file) => file.size > limits.fileBytes || !/\.(txt|md|markdown|csv)$/i.test(file.name)) ||
      files.reduce((total, file) => total + file.size, 0) > limits.totalBytes) {
    announce(badMessage);
    return;
  }

  const payload = new FormData();
  payload.set("question", question);
  for (const file of files) payload.append("files", file);
  pending = true;
  for (const control of [sourceInput, questionInput, button]) control.disabled = true;
  announce("Searching selected files…");
  try {
    const response = await fetch("/api/experimental/corpus-search", {
      method: "POST",
      body: payload,
      credentials: "omit",
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(45_000),
    });
    if (!response.ok || !show(await response.json())) announce(badMessage);
  } catch {
    announce(badMessage);
  } finally {
    pending = false;
    for (const control of [sourceInput, questionInput, button]) control.disabled = false;
  }
});
