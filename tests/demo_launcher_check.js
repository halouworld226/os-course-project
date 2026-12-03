const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const source = fs.readFileSync('static/demo-launcher.js', 'utf8');
async function scenario(blocked, failed) {
  const elements = {'demo-start': {}, 'demo-message': {}, 'demo-operation': {value: 'grayscale'}};
  const windows = [], requests = [];
  const context = {
    document: {getElementById: id => elements[id], querySelectorAll: () => [0,1,2,3].map(() => ({files: []}))},
    screen: {availWidth: 1600, availHeight: 1000},
    Uint8Array, btoa: value => Buffer.from(value, 'binary').toString('base64'),
    window: {open(url, name) {
      if (blocked && windows.length === 2) return null;
      const w = {url, name, closed: false, close() { this.closed = true; }};
      windows.push(w); return w;
    }},
    setTimeout: fn => { fn(); },
    fetch: async (url, options) => {
      requests.push({url, options});
      if (url.startsWith('/api/demo/sample?')) return {ok: true, arrayBuffer: async () => Buffer.from('P6\n512 512\n255\n' + 'x'.repeat(16))};
      return {ok: !failed, json: async () => failed ? {error: 'invalid image'} : options ?
        {jobs: [0,1,2,3].map(i => ({status: {job_id: String(i)}}))} :
        {state: 'complete', jobs: [0,1,2,3].map(() => ({verification: {passed: true}}))}};
    }
  };
  vm.runInNewContext(source, context);
  await elements['demo-start'].onclick();
  if (blocked) {
    assert.equal(requests.length, 0);
    assert(windows.every(w => w.closed));
  } else if (failed) {
    assert.equal(windows.length, 4);
    assert(windows.every(w => w.closed));
    assert.equal(elements['demo-message'].textContent, 'invalid image');
  } else {
    assert.equal(windows.length, 4);
    assert.deepEqual(windows.map(w => w.url), [0,1,2,3].map(i => `/worker.html?slot=${i}`));
    assert.equal(requests.filter(r => r.options?.method === 'POST').length, 1);
    await elements['demo-start'].onclick();
    assert.equal(windows.length, 4, 'repeat run reuses the same four windows');
  }
}
(async () => {
  await scenario(false, false);
  await scenario(true, false);
  await scenario(false, true);
  assert(!fs.readFileSync('static/demo.js','utf8').includes('window.open'));
  assert(!fs.readFileSync('static/demo.html','utf8').includes('<button'));
  console.log('PASS: exactly four reusable windows, one submission, failure cleanup, observer cannot spawn children');
})().catch(e => { console.error(e); process.exitCode = 1; });
