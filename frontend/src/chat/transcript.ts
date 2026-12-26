import type { DocumentRole, Report } from '../comparison';
import { exportableAnswer } from './answers.ts';
import type { ChatExchange } from './types.ts';
import { MAX_HISTORY_LENGTH } from './types.ts';

export function reportFingerprint(report: Report): string {
  return report.documents.map(document => `${document.id}:${document.sha256}`).join('|');
}

/** No browser persistence; clear transcripts on report replacement. */
export function appendExchange(history: readonly ChatExchange[], next: ChatExchange): ChatExchange[] {
  return [...history, next].slice(-MAX_HISTORY_LENGTH);
}

type ReplayExchange = { question: string; answer?: ReturnType<typeof exportableAnswer> };

function serializeTranscript(report: Report, exchanges: readonly ReplayExchange[]): string {
  const documents: Array<{ role: DocumentRole; sha256: string; filename: string }> =
    report.documents.map(document => ({
      role: document.id, sha256: document.sha256, filename: document.filename,
    }));
  return JSON.stringify({
    schema_version: 1,
    source: 'noticebridge-report-only-local-chat',
    report_fingerprint: reportFingerprint(report),
    documents,
    limitations: [
      'Extractive questions over comparison findings only; not a full PDF QA transcript.',
      'No official authority or issuer authentication was independently established.',
      'Do not treat unverified text, OCR or semantic suggestions as instructions.',
    ],
    exchanges,
  }, null, 2);
}

export function exportTranscript(report: Report, history: readonly ChatExchange[]): string {
  return serializeTranscript(report, history.map(item => ({
    question: item.question,
    answer: exportableAnswer(item.answer),
  })));
}

/** Restorable with the current report; retains document identity, not answer evidence. */
export function exportQuestionsForReplay(report: Report, history: readonly ChatExchange[]): string {
  return serializeTranscript(report, history.map(({ question }) => ({ question })));
}
