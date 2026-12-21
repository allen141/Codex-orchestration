export function formatDuration(seconds){if(typeof seconds!=="number"||!Number.isFinite(seconds)||seconds<0)return"unknown";const n=Math.floor(seconds),h=Math.floor(n/3600),m=Math.floor(n%3600/60),s=n%60;return h?`${h}h ${m}m`:m?`${m}m ${s}s`:`${s}s`}

export function historicalWorkerSummary(data) {
  if (data.delegated_count == null) return 'Worker count unavailable';
  return `${data.delegated_count} worker · ${Math.max(0,data.open_count-data.delegated_count)} other sessions`;
}
