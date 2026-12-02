/* NoticeBridge AI: offline literal relocation review. Apache-2.0. */
(function (root) {
  'use strict';
  const MAX_SNAPSHOT = 20 * 1024 * 1024;
  const MAX_PLAN = 16 * 1024 * 1024;
  const MAX_SELECTION = 4 * 1024 * 1024;
  const MAX_PDF = 10 * 1024 * 1024;
  const MAX_REFS = 6000;
  const MAX_CANDIDATES = 24;
  const STATES = ['same_coordinate', 'unique_literal', 'ambiguous', 'not_found', 'unmapped'];
  const KINDS = ['annotation', 'citation', 'label'];
  const SHA = /^[0-9a-f]{64}$/;
  const SNAPSHOT_POLICY = 'Private native text and geometry; not certified transcription or issuer authenticity.';
  const NATIVE_POLICY = 'Private native extracted text; geometry is a layout hint; not certified PDF transcription.';
  const PLAN_POLICY = 'Literal candidate coordinates only; no approval transfer, equivalence or authority claim.';
  const SELECTION_POLICY = 'Explicit candidate decisions only; not a verified review or approval transfer.';
  const encoder = new TextEncoder();
  const decoder = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });
  function fail() { throw new Error('Invalid, mismatched or oversized local review artifact.'); }
  function object(value, keys) {
    if (!value || typeof value !== 'object' || Array.isArray(value) ||
        Object.keys(value).length !== keys.length ||
        keys.some(key => !Object.hasOwn(value, key))) fail();
    return value;
  }
  function list(value, maximum, minimum = 0) {
    if (!Array.isArray(value) || value.length < minimum || value.length > maximum) fail();
    return value;
  }
  function integer(value, minimum, maximum) {
    if (!Number.isSafeInteger(value) || value < minimum || value > maximum) fail();
    return value;
  }
  function bool(value) { if (typeof value !== 'boolean') fail(); return value; }
  function sha(value) { if (typeof value !== 'string' || !SHA.test(value)) fail(); return value; }
  function nullableSha(value) { return value === null ? null : sha(value); }
  function scalar(value) {
    if (typeof value !== 'string') fail();
    // Do not silently normalize isolated UTF-16 surrogates to U+FFFD.
    if (decoder.decode(encoder.encode(value)) !== value) fail();
    return value;
  }
  function bytes(value, maximum) {
    if (!(value instanceof Uint8Array) || !value.byteLength || value.byteLength > maximum) fail();
    return value;
  }
  function strictJson(raw, maximum) {
    bytes(raw, maximum);
    let text;
    try { text = decoder.decode(raw); } catch { return fail(); }
    let pos = 0, tokens = 0;
    const number = /(?:true|false|null|-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?)/y;
    function whitespace() {
      while (text[pos] === ' ' || text[pos] === '\n' || text[pos] === '\t' || text[pos] === '\r') pos++;
    }
    function token() { if (++tokens > 4_000_000) fail(); }
    function string() {
      const start = pos++;
      while (pos < text.length) {
        const ch = text[pos++];
        if (ch === '\\') pos++;
        else if (ch === '"') {
          try { return scalar(JSON.parse(text.slice(start, pos))); } catch { return fail(); }
        }
      }
      return fail();
    }
    function value(depth) {
      if (depth > 64) fail();
      token(); whitespace();
      const ch = text[pos];
      if (ch === '{' || ch === '[') {
        const isObject = ch === '{', close = isObject ? '}' : ']', keys = new Set();
        pos++; whitespace();
        if (text[pos] === close) { pos++; return; }
        while (true) {
          if (isObject) {
            token();
            if (text[pos] !== '"') fail();
            const key = string();
            if (keys.has(key)) fail();
            keys.add(key); whitespace();
            if (text[pos++] !== ':') fail();
          }
          value(depth + 1); whitespace();
          if (text[pos] === close) { pos++; return; }
          if (text[pos++] !== ',') fail();
          whitespace();
        }
      }
      if (ch === '"') { string(); return; }
      number.lastIndex = pos;
      const match = number.exec(text);
      if (!match) fail();
      if (/^[-0-9]/.test(match[0]) && !Number.isFinite(Number(match[0]))) fail();
      pos = number.lastIndex;
    }
    value(0); whitespace();
    if (pos !== text.length) fail();
    try { return JSON.parse(text); } catch { return fail(); }
  }
  async function hash(value, cryptoImpl = root.crypto) {
    if (!cryptoImpl?.subtle || !(value instanceof Uint8Array)) fail();
    const result = await cryptoImpl.subtle.digest('SHA-256', value);
    return [...new Uint8Array(result)].map(byte => byte.toString(16).padStart(2, '0')).join('');
  }
  function header(value, format, policy) {
    if (value.format !== format || value.version !== 1 || value.policy !== policy ||
        value.authority_verified !== false) fail();
  }
  function coordinate(value) {
    object(value, ['document_id', 'page', 'ordinal']);
    return { document_id: sha(value.document_id), page: integer(value.page, 1, 80),
      ordinal: integer(value.ordinal, 1, 999999) };
  }
  function key(value) { return `${value.document_id}:${value.page}:${value.ordinal}`; }
  function compare(left, right) {
    if (left.document_id !== right.document_id) return left.document_id < right.document_id ? -1 : 1;
    return left.page - right.page || left.ordinal - right.ordinal;
  }
  function pageList(value, processed) {
    list(value, processed);
    let previous = 0;
    for (const page of value) {
      integer(page, 1, processed);
      if (page <= previous) fail();
      previous = page;
    }
    return value;
  }
  function finite(value) {
    if (typeof value !== 'number' || !Number.isFinite(value) || Math.abs(value) > 1e9) fail();
    return value;
  }
  function snapshot(raw) {
    const value = object(strictJson(raw, MAX_SNAPSHOT),
      ['format', 'version', 'policy', 'authority_verified', 'sources']);
    header(value, 'noticebridge-collection-native-snapshot', SNAPSHOT_POLICY);
    const documents = new Map(), fragments = new Map();
    let totalUnits = 0, previousId = '';
    for (const outer of list(value.sources, 6, 1)) {
      object(outer, ['format', 'version', 'policy', 'authority_verified', 'sources']);
      header(outer, 'noticebridge-native-corpus-snapshot', NATIVE_POLICY);
      const source = object(list(outer.sources, 1, 1)[0], ['role', 'sha256', 'page_count',
        'processed_pages', 'missing_pages', 'limited_pages', 'limited', 'passages']);
      const id = sha(source.sha256);
      if (id <= previousId || source.role !== 'original') fail();
      previousId = id;
      const physical = integer(source.page_count, 1, 1_000_000);
      const processed = integer(source.processed_pages, 0, Math.min(physical, 80));
      const missing = pageList(source.missing_pages, processed);
      const limited = pageList(source.limited_pages, processed);
      const isLimited = bool(source.limited);
      if (!isLimited && (processed !== physical || limited.length)) fail();
      const byText = new Map(), present = new Set();
      let prior = { document_id: id, page: 0, ordinal: 0 }, units = 0;
      for (const row of list(source.passages, 6000)) {
        const hasPosition = row && Object.hasOwn(row, 'position');
        object(row, ['role', 'page', 'ordinal', 'text', ...(hasPosition ? ['position'] : [])]);
        const position = { document_id: id, page: integer(row.page, 1, processed),
          ordinal: integer(row.ordinal, 1, 999999) };
        const text = scalar(row.text);
        if (row.role !== 'original' || compare(position, prior) <= 0 || !text.trim() ||
            text.trim() !== text || text.length > 900) fail();
        if (hasPosition) {
          const geometry = object(row.position, ['x0', 'x1', 'y', 'height']);
          for (const name of Object.keys(geometry)) finite(geometry[name]);
          if (geometry.x1 <= geometry.x0 || geometry.height < 1) fail();
        }
        units += text.length; totalUnits += text.length;
        if (units > 800000 || totalUnits > 2000000) fail();
        const fragment = { coordinate: position, text };
        fragments.set(key(position), fragment);
        if (fragments.size > 18000) fail();
        if (!byText.has(text)) byText.set(text, []);
        byText.get(text).push(position);
        present.add(position.page); prior = position;
      }
      const absent = Array.from({ length: processed }, (_, index) => index + 1)
        .filter(page => !present.has(page));
      if (absent.join(',') !== missing.join(',')) fail();
      documents.set(id, { byText, unlimited: !isLimited && !missing.length && !limited.length &&
        physical === processed });
    }
    return { documents, fragments };
  }
  function exactCoordinateList(value, expected) {
    list(value, MAX_CANDIDATES);
    if (value.length !== expected.length) fail();
    for (let i = 0; i < value.length; i++) {
      if (key(coordinate(value[i])) !== key(expected[i])) fail();
    }
  }
  function counter(value, names, maximum) {
    object(value, names);
    const result = {};
    for (const name of names) result[name] = integer(value[name], 0, maximum);
    return result;
  }
  function sameCounts(left, right, names) {
    return names.every(name => left[name] === right[name]);
  }
  function zeroes(names) { return Object.fromEntries(names.map(name => [name, 0])); }
  async function loadReview(planBytes, leftBytes, rightBytes, cryptoImpl = root.crypto) {
    const plan = object(strictJson(planBytes, MAX_PLAN), ['format', 'version', 'policy',
      'authority_verified', 'answer_accuracy_verified', 'native_extraction_replayed',
      'pdf_bytes_verified', 'semantic_equivalence_verified', 'previous_approval_transferred',
      'left_snapshot_sha256', 'right_snapshot_sha256', 'pairs', 'counts', 'reference_count',
      'distinct_references', 'collision_rows', 'truncated_rows', 'rows', 'packet_sha256',
      'labels_sha256', 'packet_structural_audit_performed', 'label_coordinates_checked']);
    header(plan, 'noticebridge-collection-evidence-relocation', PLAN_POLICY);
    for (const name of ['answer_accuracy_verified', 'native_extraction_replayed', 'pdf_bytes_verified',
      'semantic_equivalence_verified', 'previous_approval_transferred']) if (plan[name] !== false) fail();
    if ((nullableSha(plan.packet_sha256) !== null) !== bool(plan.packet_structural_audit_performed) ||
        (nullableSha(plan.labels_sha256) !== null) !== bool(plan.label_coordinates_checked) ||
        (!plan.packet_structural_audit_performed && !plan.label_coordinates_checked)) fail();
    const [planSha, leftSha, rightSha] = await Promise.all([
      hash(bytes(planBytes, MAX_PLAN), cryptoImpl), hash(bytes(leftBytes, MAX_SNAPSHOT), cryptoImpl),
      hash(bytes(rightBytes, MAX_SNAPSHOT), cryptoImpl),
    ]);
    if (sha(plan.left_snapshot_sha256) !== leftSha || sha(plan.right_snapshot_sha256) !== rightSha) fail();
    const left = snapshot(leftBytes), right = snapshot(rightBytes), mapping = new Map(), used = new Set();
    let previous = '';
    for (const pair of list(plan.pairs, 6)) {
      object(pair, ['left', 'right']);
      const a = sha(pair.left), b = sha(pair.right);
      if (a <= previous || !left.documents.has(a) || !right.documents.has(b) || used.has(b)) fail();
      previous = a; mapping.set(a, b); used.add(b);
    }
    const counts = zeroes(STATES), rows = new Map(), collisionTargets = new Map();
    let totalRefs = 0, truncated = 0, prior = null;
    for (const raw of list(plan.rows, MAX_REFS)) {
      object(raw, ['source', 'text_sha256', 'reference_counts', 'target_document_id',
        'target_coverage_unlimited', 'state', 'candidate_count', 'candidates_truncated',
        'same_coordinate_present', 'candidates', 'unique_target_collision', 'fresh_review_required']);
      const source = coordinate(raw.source), sourceKey = key(source);
      if (prior && compare(source, prior) <= 0) fail();
      prior = source;
      const fragment = left.fragments.get(sourceKey);
      if (!fragment || sha(raw.text_sha256) !== await hash(encoder.encode(fragment.text), cryptoImpl)) fail();
      const refs = counter(raw.reference_counts, KINDS, MAX_REFS);
      const amount = KINDS.reduce((sum, kind) => sum + refs[kind], 0);
      if (!amount || (refs.annotation || refs.citation) && !plan.packet_structural_audit_performed ||
          refs.label && !plan.label_coordinates_checked) fail();
      totalRefs += amount;
      if (totalRefs > MAX_REFS) fail();
      const targetId = mapping.get(source.document_id) ?? null;
      if (raw.target_document_id !== targetId) fail();
      const target = targetId === null ? null : right.documents.get(targetId);
      if (raw.target_coverage_unlimited !== (target?.unlimited ?? null)) fail();
      const matches = target?.byText.get(fragment.text) ?? [];
      const same = matches.find(item => item.page === source.page && item.ordinal === source.ordinal);
      const state = !target ? 'unmapped' : !matches.length ? 'not_found' : matches.length > 1 ?
        'ambiguous' : same ? 'same_coordinate' : 'unique_literal';
      const shown = matches.slice(0, MAX_CANDIDATES);
      if (same && !shown.includes(same)) shown[shown.length - 1] = same;
      const capped = shown.length < matches.length;
      if (raw.state !== state || raw.candidate_count !== matches.length ||
          raw.candidates_truncated !== capped || raw.same_coordinate_present !== Boolean(same) ||
          raw.fresh_review_required !== true) fail();
      exactCoordinateList(raw.candidates, shown);
      bool(raw.unique_target_collision);
      if (state === 'unique_literal' || state === 'same_coordinate') {
        const targetKey = key(shown[0]);
        collisionTargets.set(targetKey, (collisionTargets.get(targetKey) || 0) + 1);
      }
      counts[state]++;
      if (capped) truncated++;
      rows.set(sourceKey, { ...raw, source, text: fragment.text,
        candidates: shown.map(item => ({ ...item })) });
    }
    let collisionRows = 0;
    for (const row of rows.values()) {
      const collision = (row.state === 'unique_literal' || row.state === 'same_coordinate') &&
        collisionTargets.get(key(row.candidates[0])) > 1;
      if (row.unique_target_collision !== collision) fail();
      if (collision) collisionRows++;
    }
    if (!sameCounts(counter(plan.counts, STATES, MAX_REFS), counts, STATES) ||
        plan.reference_count !== totalRefs || plan.distinct_references !== rows.size ||
        plan.collision_rows !== collisionRows || plan.truncated_rows !== truncated) fail();
    return { planSha, leftSha, rightSha, rows, counts, collisionRows, truncated,
      leftIds: [...left.documents.keys()], rightIds: [...right.documents.keys()] };
  }
  function validateDecisions(review, decisions) {
    if (!(decisions instanceof Map) || decisions.size > MAX_REFS) fail();
    const seen = new Set();
    for (const [sourceKey, target] of decisions) {
      const row = review.rows.get(sourceKey);
      if (!row) fail();
      if (target !== null) {
        const targetKey = key(coordinate(target));
        if (seen.has(targetKey) || !row.candidates.some(item => key(item) === targetKey)) fail();
        seen.add(targetKey);
      }
    }
  }
  function setDecision(review, decisions, sourceKey, target) {
    const next = new Map(decisions);
    if (target === undefined) next.delete(sourceKey);
    else next.set(sourceKey, target === null ? null : coordinate(target));
    validateDecisions(review, next);
    return next;
  }
  function encodeSelection(review, decisions) {
    validateDecisions(review, decisions);
    const value = { format: 'noticebridge-collection-relocation-selection', version: 1,
      policy: SELECTION_POLICY, authority_verified: false, plan_sha256: review.planSha,
      decisions: [...decisions].map(([sourceKey, target]) => ({ source: review.rows.get(sourceKey).source,
        action: target === null ? 'skip' : 'queue', target })).sort((a, b) => compare(a.source, b.source)) };
    return bytes(encoder.encode(JSON.stringify(value, null, 2) + '\n'), MAX_SELECTION);
  }
  function decodeSelection(review, raw) {
    const value = object(strictJson(raw, MAX_SELECTION), ['format', 'version', 'policy',
      'authority_verified', 'plan_sha256', 'decisions']);
    header(value, 'noticebridge-collection-relocation-selection', SELECTION_POLICY);
    if (value.plan_sha256 !== review.planSha) fail();
    let previous = null;
    const decisions = new Map();
    for (const row of list(value.decisions, MAX_REFS)) {
      object(row, ['source', 'action', 'target']);
      const source = coordinate(row.source);
      if (previous && compare(source, previous) <= 0) fail();
      previous = source;
      if (row.action === 'skip' && row.target === null) decisions.set(key(source), null);
      else if (row.action === 'queue') decisions.set(key(source), coordinate(row.target));
      else fail();
    }
    validateDecisions(review, decisions);
    return decisions;
  }
  function filteredRows(review, decisions, { state = 'all', status = 'all', query = '' } = {}) {
    if (state !== 'all' && !STATES.includes(state) || !['all', 'pending', 'queued', 'skipped'].includes(status) ||
        typeof query !== 'string' || query.length > 100) fail();
    const needle = query.trim().toLowerCase();
    return [...review.rows.values()].filter(row => {
      const id = key(row.source), decision = decisions.get(id);
      return (state === 'all' || row.state === state) &&
        (status === 'all' || status === 'pending' && !decisions.has(id) ||
          status === 'queued' && decision != null || status === 'skipped' && decision === null) &&
        (!needle || row.text.toLowerCase().includes(needle) || id.includes(needle));
    });
  }
  async function verifyPdf(raw, expected, cryptoImpl = root.crypto) {
    bytes(raw, MAX_PDF); sha(expected);
    if (raw.length < 5 || String.fromCharCode(...raw.slice(0, 5)) !== '%PDF-') fail();
    if (await hash(raw, cryptoImpl) !== expected) fail();
    return expected;
  }
  const api = { MAX_SNAPSHOT, MAX_PLAN, MAX_SELECTION, MAX_PDF, STATES, key, strictJson, hash,
    snapshot, loadReview, setDecision, validateDecisions, encodeSelection, decodeSelection,
    filteredRows, verifyPdf };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.RelocationCore = api;
})(typeof globalThis === 'object' ? globalThis : this);
