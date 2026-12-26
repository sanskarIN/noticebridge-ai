/** An extraction can finish successfully without any passages the index accepts. */
export function pdfSearchPresentation(indexedPassages: number | undefined, loading: boolean) {
  return {
    canSearch: !loading && indexedPassages !== undefined && indexedPassages > 0,
    empty: !loading && indexedPassages === 0,
  };
}
