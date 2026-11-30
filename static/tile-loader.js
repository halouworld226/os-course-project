/* Bound preview requests so polling/admin connections retain backend capacity. */
(function (root) {
  'use strict';
  function create(limit, load) {
    if (!Number.isInteger(limit) || limit < 1) throw new Error('Invalid concurrency');
    const pending = [];
    let active = 0;
    let cancelled = false;
    function pump() {
      while (!cancelled && active < limit && pending.length) {
        const task = pending.shift();
        active++;
        Promise.resolve().then(() => load(task.url)).then(task.resolve, task.reject).finally(() => { active--; pump(); });
      }
    }
    return {
      run(url) {
        return new Promise((resolve, reject) => {
          if (cancelled) { reject(new Error('Cancelled')); return; }
          pending.push({url, resolve, reject});
          pump();
        });
      },
      cancel() {
        cancelled = true;
        pending.splice(0).forEach(task => task.reject(new Error('Cancelled')));
      }
    };
  }
  if (typeof module !== 'undefined' && module.exports) module.exports = {create};
  else root.TileLoader = {create};
})(typeof globalThis !== 'undefined' ? globalThis : this);
