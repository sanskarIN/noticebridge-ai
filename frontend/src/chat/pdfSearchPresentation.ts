/** A completed extraction can have zero searchable passages. */
export function pdfSearchPresentation(indexedPassages: number | undefined, loading: boolean) {
  if (loading) return {
    action: 'Prepare both PDFs for search', status: 'Reading both PDFs locally\u2026',
    canSearch: false, blocked: true, empty: false,
  };
  if (indexedPassages === undefined) return {
    action: 'Prepare both PDFs for search', status: '',
    canSearch: false, blocked: false, empty: false,
  };
  if (indexedPassages === 0) return {
    action: 'PDF text search unavailable', status: 'No searchable PDF text was found in the pages checked.',
    canSearch: false, blocked: true, empty: true,
  };
  return {
    action: 'Go to PDF text search', status: 'Ready to search the printed text.',
    canSearch: true, blocked: false, empty: false,
  };
}
