type FocusTarget = Readonly<{ isConnected: boolean; focus(): void }>;
export type DocumentReviewFocus =
  | Readonly<{ kind: 'question' | 'attachment' }>
  | Readonly<{ kind: 'opener'; opener: FocusTarget }>;

/** Run after the dialog has unmounted and the background is no longer inert. */
export function focusAfterDocumentReview(
  intent: DocumentReviewFocus,
  question: FocusTarget | null,
  attachment: FocusTarget | null,
): void {
  const preferred = intent.kind === 'opener' ? intent.opener :
    intent.kind === 'question' ? question : attachment;
  if (preferred?.isConnected) preferred.focus();
  else if (question?.isConnected) question.focus();
  else if (attachment?.isConnected) attachment.focus();
}
