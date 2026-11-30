'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const scope = {module: {exports: {}}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../static/tile-state.js'), 'utf8'), scope);
const {tiles} = scope.module.exports;
const states = tiles({width: 130, height: 67, events: [
  {tile_id: 0, event: 'tile_dispatched', attempt_id: 1, worker_pid: 10},
  {tile_id: 0, event: 'tile_committed', attempt_id: 1, worker_pid: 10},
  {tile_id: 1, event: 'tile_dispatched', attempt_id: 1, worker_pid: 11},
  {tile_id: 2, event: 'tile_dispatched', attempt_id: 1, worker_pid: 12},
  {tile_id: 2, event: 'worker_exit', attempt_id: 1, worker_pid: 12},
  {tile_id: 2, event: 'tile_requeued', attempt_id: 1, worker_pid: 12},
  {tile_id: 2, event: 'tile_dispatched', attempt_id: 2, worker_pid: 13}
]});
assert.equal(states.length, 6, 'undispatched tiles must remain visible');
assert.equal(states[0].state, 'complete');
assert.equal(states[1].state, 'running');
assert.equal(states[2].state, 'running');
assert.equal(states[2].retried, true, 'retry remains observable after redispatch');
assert.equal(states[2].pid, 13);
assert.equal(states[3].state, 'waiting');
assert.deepEqual(JSON.parse(JSON.stringify(states[5])), {
  id: 5, x: 128, y: 64, width: 2, height: 3, state: 'waiting', retried: false, attempt: 0, pid: null
});
assert.equal(tiles({width: 1, height: 1, events: []}).length, 1);
assert.equal(tiles(null).length, 0);
console.log('PASS: all tile bounds, waiting/running/complete states and retry identity');
