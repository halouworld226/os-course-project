/* Derive the complete grid from dimensions and actual backend execution events. */
(function (root) {
  'use strict';
  function tiles(status) {
    if (!status || !status.width || !status.height) return [];
    const events = status.events || [];
    const latest = new Map();
    const retried = new Set();
    events.forEach(event => {
      latest.set(event.tile_id, event);
      if (event.attempt_id > 1 || event.event === 'worker_exit' || event.event === 'tile_requeued') retried.add(event.tile_id);
    });
    const result = [];
    for (let y = 0; y < status.height; y += 64) {
      for (let x = 0; x < status.width; x += 64) {
        const id = result.length;
        const event = latest.get(id);
        result.push({id, x, y, width: Math.min(64, status.width - x), height: Math.min(64, status.height - y),
          state: event?.event === 'tile_committed' ? 'complete' : event?.event === 'tile_dispatched' ? 'running' : 'waiting',
          retried: retried.has(id), attempt: event?.attempt_id || 0, pid: event?.worker_pid || null});
      }
    }
    return result;
  }
  const api = {tiles};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.TileView = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
