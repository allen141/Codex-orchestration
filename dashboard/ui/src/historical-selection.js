// Each result belongs to the selection that requested it, including retries of
// the same cutoff. Never show a previous interval under a new selection.
export function replayView(selection, result) {
  const current = result?.selection === selection ? result : null;
  const data = current?.data ?? null;
  const error = current?.error ?? '';
  const custom = 'at' in selection;
  let customLabel = '';
  if (custom) {
    const cutoff = data?.cutoff_utc;
    // The API returns canonical UTC, including fractional seconds when present.
    const timestamp = cutoff?.replace('T', ' ').replace('Z', ' UTC');
    customLabel = `Custom · ${timestamp || (error ? 'Unavailable' : 'Loading…')}`;
  }
  return {
    query: new URLSearchParams(selection).toString(),
    value: custom ? 'custom' : String(selection.step),
    customLabel,
    data,
    error,
  };
}
