'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const scope = {module: {exports: {}}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../static/tile-loader.js'), 'utf8'), scope);

(async () => {
  const pending = new Map();
  const started = [];
  const queue = scope.module.exports.create(2, url => {
    started.push(url);
    return new Promise((resolve, reject) => pending.set(url, {resolve, reject}));
  });
  const result = ['a', 'b', 'c', 'd'].map(url => queue.run(url).catch(() => 'failed'));
  await new Promise(setImmediate);
  assert.equal(started.join(','), 'a,b', 'tile requests must be bounded');
  pending.get('a').resolve('pixels-a');
  pending.get('b').reject(new Error('transient overload'));
  await new Promise(setImmediate);
  assert.equal(started.join(','), 'a,b,c,d', 'failure must release a request slot');
  pending.get('c').resolve('pixels-c');
  pending.get('d').resolve('pixels-d');
  assert.equal((await Promise.all(result)).join(','), 'pixels-a,failed,pixels-c,pixels-d');
  const cancelled = scope.module.exports.create(1, () => new Promise(() => {}));
  cancelled.run('active');
  const stopped = cancelled.run('queued').catch(() => 'cancelled');
  cancelled.cancel();
  assert.equal(await stopped, 'cancelled', 'logout must clear queued private tile requests');
  console.log('PASS: bounded tile loads, failure recovery and queued-request cancellation');
})().catch(error => { console.error(error); process.exitCode = 1; });
