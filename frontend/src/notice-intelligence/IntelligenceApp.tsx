import { type ChangeEvent, useMemo, useState } from 'react';

import { downloadJson, exportSummary } from './export';
import {
  DEFAULT_FILTERS,
  filterPriorities,
  levelCounts,
  sourceLabel,
  type Filters,
} from './metrics';
import { parseIntelligenceReport } from './parse';
import type { IntelligenceReport, RiskLevel } from './types';
import './notice-intelligence.css';

const levels: RiskLevel[] = ['critical', 'high', 'medium', 'low', 'review'];

export default function IntelligenceApp() {
  const [report, setReport] = useState<IntelligenceReport | null>(null);
  const [error, setError] = useState('');
  const [filters, setFilters] = useState<Filters>(DEFAULT_FILTERS);

  const priorities = useMemo(
    () => report ? filterPriorities(report, filters) : [],
    [report, filters],
  );
  const counts = useMemo(() => levelCounts(priorities), [priorities]);

  async function load(file: File) {
    setError('');
    try {
      const value = parseIntelligenceReport(await file.text());
      setReport(value);
      setFilters(DEFAULT_FILTERS);
    } catch {
      setReport(null);
      setError('The selected file is not a valid bounded NoticeBridge intelligence report.');
    }
  }

  function onFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0];
    if (file) void load(file);
  }

  function onSearch(event: ChangeEvent<HTMLInputElement>) {
    setFilters(previous => ({ ...previous, search: event.target.value }));
  }

  function onSource(event: ChangeEvent<HTMLSelectElement>) {
    setFilters(previous => ({
      ...previous,
      source: event.target.value as Filters['source'],
    }));
  }

  function onRisk(event: ChangeEvent<HTMLSelectElement>) {
    setFilters(previous => ({
      ...previous,
      level: event.target.value as Filters['level'],
    }));
  }

  function onReviewOnly(event: ChangeEvent<HTMLInputElement>) {
    setFilters(previous => ({
      ...previous,
      reviewOnly: event.target.checked,
    }));
  }

  return <main className="ni-shell">
    <header>
      <p className="eyebrow">Private evidence review</p>
      <h1>Notice lifecycle &amp; policy intelligence</h1>
      <p>
        Inspect deterministic lifecycle and policy wording extracted from a saved local report.
        This page never authenticates the issuer, determines legal effect, or decides applicant
        eligibility.
      </p>
    </header>

    <section className="ni-import" aria-labelledby="import-heading">
      <h2 id="import-heading">Import private intelligence</h2>
      <label className="file-label">
        Saved JSON report
        <input
          id="noticebridge-intelligence-report"
          type="file"
          accept="application/json,.json"
          onChange={onFile}
        />
      </label>
      {error && <p role="alert" className="error">{error}</p>}
      {report && <button type="button" onClick={() => {
        setReport(null);
        setFilters(DEFAULT_FILTERS);
      }}>Clear imported report</button>}
    </section>

    {report && <>
      <section className="ni-boundary">
        <strong>Evidence boundary</strong>
        <p>
          Authority verified: no · Legal effect determined: no · Eligibility determined: no ·
          Release approved: no
        </p>
      </section>

      <section className="ni-summary" aria-labelledby="summary-heading">
        <h2 id="summary-heading">Review summary</h2>
        <div className="metric-grid">
          <article>
            <b>{report.summary.lifecycle_changes}</b>
            <span>Lifecycle changes</span>
          </article>
          <article>
            <b>{report.summary.policy_changes}</b>
            <span>Policy changes</span>
          </article>
          <article>
            <b>{report.summary.ambiguous_items}</b>
            <span>Ambiguous items</span>
          </article>
          <article>
            <b>{report.summary.unchanged_structured_items}</b>
            <span>Unchanged structured items</span>
          </article>
        </div>
        <div className="risk-strip">
          {levels.map(level => <span key={level}><b>{counts[level]}</b> {level}</span>)}
        </div>
      </section>

      <section className="ni-review" aria-labelledby="review-heading">
        <div className="review-head">
          <div>
            <h2 id="review-heading">Evidence-linked review queue</h2>
            <p>{priorities.length} item(s) match the current filters.</p>
          </div>
          <button
            type="button"
            onClick={() => downloadJson(
              exportSummary(report, filters),
              'noticebridge-intelligence-review.json',
            )}
          >Export filtered JSON</button>
        </div>

        <div className="filters">
          <label>
            Search
            <input type="search" value={filters.search} onChange={onSearch} />
          </label>
          <label>
            Source
            <select value={filters.source} onChange={onSource}>
              <option value="all">All</option>
              <option value="lifecycle">Lifecycle</option>
              <option value="policy">Policy</option>
            </select>
          </label>
          <label>
            Risk
            <select value={filters.level} onChange={onRisk}>
              <option value="all">All</option>
              {levels.map(level => <option key={level} value={level}>{level}</option>)}
            </select>
          </label>
          <label className="checkbox">
            <input type="checkbox" checked={filters.reviewOnly} onChange={onReviewOnly} />
            Review-only queue
          </label>
          <button type="button" onClick={() => setFilters(DEFAULT_FILTERS)}>Clear filters</button>
        </div>

        <div className="queue">
          {priorities.map(item => <article key={item.id} className={`priority ${item.level}`}>
            <div className="priority-meta">
              <span>{item.source}</span>
              <span>{item.level}</span>
              <span>rank {item.rank}</span>
            </div>
            <h3>{item.title}</h3>
            <p>{item.detail}</p>
            <small>{sourceLabel(item)}</small>
            <p className="caution">
              Printed source evidence only. Verify the official notice before acting.
            </p>
          </article>)}
          {!priorities.length && <p className="empty">No review items match these filters.</p>}
        </div>
      </section>

      <details className="warnings">
        <summary>Report warnings ({report.warnings.length})</summary>
        <ul>{report.warnings.map((warning, index) => <li key={index}>{warning}</li>)}</ul>
      </details>
    </>}
  </main>;
}
