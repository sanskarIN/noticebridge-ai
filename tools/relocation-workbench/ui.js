/* Local DOM-only reviewer interface. Never renders imported text as HTML. */
(function () {
  'use strict';
  const C = globalThis.RelocationCore;
  const $ = id => document.getElementById(id);
  const PAGE_SIZE = 8;
  const names = { same_coordinate: 'Same coordinate', unique_literal: 'Unique literal',
    ambiguous: 'Multiple literal matches', not_found: 'No literal match', unmapped: 'No mapped document' };
  let review = null, decisions = new Map(), generation = 0, pdfGeneration = 0, page = 1;
  const verified = { left: new Set(), right: new Set() };
  function element(name, text, className) {
    const node = document.createElement(name);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }
  function status(id, text) { $(id).textContent = text; }
  function coordinate(row) { return `Document ${row.document_id.slice(0, 12)}… · page ${row.page} · fragment ${row.ordinal}`; }
  async function fileBytes(input, max) {
    const file = input.files?.[0];
    if (!file || !file.size || file.size > max) throw new Error('File size');
    const raw = new Uint8Array(await file.arrayBuffer());
    if (raw.byteLength !== file.size || raw.byteLength > max) throw new Error('File changed');
    return raw;
  }
  function resetSession() {
    generation++; pdfGeneration++;
    review = null; decisions = new Map(); page = 1;
    verified.left.clear(); verified.right.clear();
    $('workspace').hidden = true;
    $('rows').replaceChildren(); $('counts').replaceChildren();
    $('pdf-id').replaceChildren();
    for (const id of ['pdf-file', 'selection-file']) $(id).value = '';
    for (const id of ['pdf-status', 'decision-message', 'export-status', 'hashes', 'warnings']) status(id, '');
    $('load').disabled = false;
  }
  function markInputChanged() {
    resetSession();
    status('message', 'Inputs changed. Verify all three files again before making decisions.');
  }
  async function load() {
    resetSession();
    const token = generation;
    $('load').disabled = true;
    status('message', 'Checking local snapshots and literal candidates…');
    try {
      const [plan, left, right] = await Promise.all([fileBytes($('plan-file'), C.MAX_PLAN),
        fileBytes($('left-file'), C.MAX_SNAPSHOT), fileBytes($('right-file'), C.MAX_SNAPSHOT)]);
      const loaded = await C.loadReview(plan, left, right);
      if (token !== generation) return;
      review = loaded;
      $('workspace').hidden = false;
      $('state').value = $('decision').value = 'all'; $('query').value = '';
      status('hashes', `Plan SHA-256: ${loaded.planSha}\nEarlier: ${loaded.leftSha}\nTarget: ${loaded.rightSha}`);
      status('warnings', `${loaded.collisionRows} rows share a unique target with another old fragment. ` +
        `${loaded.truncated} rows have more candidates than the bounded preview. ` +
        'Literal matches do not establish the meaning or validity of revised notices.');
      updatePdfOptions(); render();
      status('message', 'Snapshot fingerprints and candidate coordinates checked. No PDF extraction or prior packet audit replayed.');
    } catch {
      if (token === generation) status('message', 'Files could not be verified. Check that they belong to the exact same relocation plan.');
    } finally {
      if (token === generation) $('load').disabled = false;
    }
  }
  function updatePdfOptions() {
    pdfGeneration++;
    if (!review) return;
    const ids = $('pdf-side').value === 'left' ? review.leftIds : review.rightIds;
    $('pdf-id').replaceChildren(...ids.map(id => {
      const option = element('option', `${id.slice(0, 16)}…`); option.value = id; option.title = id; return option;
    }));
    $('pdf-file').value = ''; status('pdf-status', '');
  }
  async function verifyPdf() {
    if (!review) return;
    const token = ++pdfGeneration, session = generation;
    const side = $('pdf-side').value, id = $('pdf-id').value;
    verified[side].delete(id);
    status('pdf-status', 'Checking selected PDF bytes…');
    try {
      await C.verifyPdf(await fileBytes($('pdf-file'), C.MAX_PDF), id);
      if (token !== pdfGeneration || session !== generation) return;
      verified[side].add(id);
      status('pdf-status', 'Exact PDF fingerprint matched. Review the actual printed pages separately.');
    } catch {
      if (token === pdfGeneration && session === generation) status('pdf-status', 'PDF fingerprint did not match or file is invalid.');
    }
    if (session === generation) render();
  }
  function renderCounts() {
    const queued = [...decisions.values()].filter(value => value !== null).length;
    const skipped = decisions.size - queued;
    const entries = [['References', review.rows.size], ['Queued', queued], ['Skipped', skipped],
      ['Undecided', review.rows.size - decisions.size], ['Earlier PDF fingerprints', verified.left.size],
      ['Target PDF fingerprints', verified.right.size]];
    $('counts').replaceChildren(...entries.map(([label, value]) => {
      const box = element('div'); box.append(element('strong', String(value)), element('span', label)); return box;
    }));
  }
  function choose(id, target) {
    try {
      decisions = C.setDecision(review, decisions, id, target);
      status('decision-message', 'Decision recorded locally. It is not an approval.');
    } catch {
      status('decision-message', 'That candidate cannot be selected, or is already selected for another old fragment.');
    }
    render(id);
  }
  function evidenceRow(row) {
    const id = C.key(row.source), selected = decisions.get(id);
    const article = element('article', undefined, 'evidence');
    const heading = element('div', undefined, 'evidence-heading');
    heading.append(element('h3', names[row.state]), element('span', !decisions.has(id) ? 'Undecided' :
      selected === null ? 'Skipped' : 'Queued for fresh review', 'muted'));
    article.append(heading);
    const grid = element('div', undefined, 'evidence-grid');
    const earlier = element('div');
    earlier.append(element('h3', 'Earlier fragment'), element('p', coordinate(row.source), 'coordinate'),
      element('p', row.text, 'quote'), element('p', `Annotations: ${row.reference_counts.annotation} · Citations: ${row.reference_counts.citation} · Labels: ${row.reference_counts.label}`, 'muted'));
    const target = element('div');
    target.append(element('h3', 'Target literal candidates'));
    if (row.target_coverage_unlimited === false) target.append(element('p', 'Target native coverage is limited. Absence of a match does not establish removal.', 'warning'));
    if (row.unique_target_collision) target.append(element('p', 'Another earlier fragment shares this unique target. Resolve the collision explicitly.', 'warning'));
    if (row.candidates_truncated) target.append(element('p', `Showing ${row.candidates.length} of ${row.candidate_count} literal matches.`, 'warning'));
    if (!row.candidates.length) target.append(element('p', 'No candidate available. You may skip or leave undecided.', 'muted'));
    else {
      target.append(element('p', row.text, 'quote'));
      const list = element('div', undefined, 'candidate-list');
      for (const candidate of row.candidates) {
        const label = element('label');
        const radio = element('input'); radio.type = 'radio'; radio.name = `candidate-${id}`;
        radio.checked = selected != null && C.key(selected) === C.key(candidate);
        radio.addEventListener('change', () => choose(id, candidate));
        label.append(radio, element('span', coordinate(candidate))); list.append(label);
      }
      target.append(list);
    }
    grid.append(earlier, target); article.append(grid);
    const actions = element('div', undefined, 'bar');
    for (const [label, decision] of [['Skip explicitly', null], ['Clear decision', undefined]]) {
      const button = element('button', label, 'secondary'); button.type = 'button';
      button.dataset.row = id;
      button.addEventListener('click', () => choose(id, decision)); actions.append(button);
    }
    article.append(actions);
    return article;
  }
  function render(focusId) {
    if (!review) return;
    renderCounts();
    const rows = C.filteredRows(review, decisions, { state: $('state').value,
      status: $('decision').value, query: $('query').value });
    const pages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE)); page = Math.min(page, pages);
    const start = (page - 1) * PAGE_SIZE;
    const shown = rows.slice(start, start + PAGE_SIZE);
    $('rows').replaceChildren(...shown.map(evidenceRow));
    if (!rows.length) $('rows').append(element('p', 'No rows match the current filters.', 'muted'));
    status('page-status', `${rows.length ? start + 1 : 0}–${start + shown.length} of ${rows.length}`);
    $('previous').disabled = page <= 1; $('next').disabled = page >= pages;
    if (focusId) [...$('rows').querySelectorAll('button[data-row]')].find(node => node.dataset.row === focusId)?.focus();
  }
  function download() {
    if (!review) return;
    try {
      const raw = C.encodeSelection(review, decisions);
      const url = URL.createObjectURL(new Blob([raw], { type: 'application/json' }));
      const link = element('a'); link.href = url; link.download = 'relocation-selection.json';
      document.body.append(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      status('export-status', 'Decision file prepared. Run the independent Python queue or reconciliation command.');
    } catch { status('export-status', 'Cannot export invalid or oversized selections.'); }
  }
  async function restore() {
    if (!review) return;
    const token = generation, original = decisions;
    try {
      const raw = await fileBytes($('selection-file'), C.MAX_SELECTION);
      if (token !== generation || decisions !== original) return;
      const restored = C.decodeSelection(review, raw);
      if (decisions.size && !globalThis.confirm('Replace all current decisions with the selected file?')) return;
      decisions = restored; render(); status('export-status', 'Selection restored. No approval or evaluation was carried forward.');
    } catch {
      if (token === generation) status('export-status', 'Selection rejected. Current decisions were not changed.');
    }
  }
  for (const id of ['plan-file', 'left-file', 'right-file']) $(id).addEventListener('change', markInputChanged);
  $('load').addEventListener('click', load);
  $('clear').addEventListener('click', () => {
    if (decisions.size && !globalThis.confirm('Discard all current decisions?')) return;
    resetSession();
    for (const id of ['plan-file', 'left-file', 'right-file']) $(id).value = '';
    status('message', 'Local session cleared.');
  });
  $('pdf-side').addEventListener('change', updatePdfOptions);
  $('pdf-id').addEventListener('change', () => { pdfGeneration++; $('pdf-file').value = ''; status('pdf-status', ''); });
  $('pdf-file').addEventListener('change', verifyPdf);
  for (const id of ['state', 'decision', 'query']) $(id).addEventListener('input', () => { page = 1; render(); });
  $('previous').addEventListener('click', () => { if (page > 1) page--; render(); });
  $('next').addEventListener('click', () => { page++; render(); });
  $('restore').addEventListener('click', restore);
  $('export').addEventListener('click', download);
})();
