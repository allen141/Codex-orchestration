// Refresh only while the page is visible. A hidden page cancels its request
// and interval; a returning page immediately starts a new observation.
export const LIVE_REFRESH_MS = 10000;

export function observeLive({document, window, fetch, onData, onError, endpoint = '/api/live/overview'}) {
  let interval;
  let request;
  let closed = false;

  async function refresh() {
    if (closed || document.hidden || request) return;
    const controller = new AbortController();
    request = controller;
    const timeout = window.setTimeout(() => controller.abort(), 8000);
    try {
      const response = await fetch(endpoint, {signal: controller.signal, cache: 'no-store'});
      if (!response.ok) throw Error();
      const data = await response.json();
      if (request === controller && !closed && !document.hidden) onData(data);
    } catch {
      if (request === controller && !closed && !document.hidden) onError();
    } finally {
      window.clearTimeout(timeout);
      if (request === controller) request = undefined;
    }
  }

  function pause() {
    window.clearInterval(interval);
    interval = undefined;
    const pending = request;
    request = undefined;
    pending?.abort();
  }

  function resume() {
    if (closed || document.hidden || interval !== undefined) return;
    refresh();
    interval = window.setInterval(refresh, LIVE_REFRESH_MS);
  }

  function visibility() {
    if (document.hidden) pause();
    else resume();
  }

  document.addEventListener('visibilitychange', visibility);
  window.addEventListener('pagehide', pause);
  window.addEventListener('pageshow', resume);
  resume();
  return {
    refresh,
    close() {
      closed = true;
      pause();
      document.removeEventListener('visibilitychange', visibility);
      window.removeEventListener('pagehide', pause);
      window.removeEventListener('pageshow', resume);
    },
  };
}
