const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const source = fs.readFileSync('static/demo-launcher.js', 'utf8');
async function scenario(blocked, failed) {
  const elements = {'demo-start': {}, 'demo-message': {}, 'demo-operation': {value: 'grayscale'}, 'demo-links': {children:[],replaceChildren(){this.children=[];},append(child){this.children.push(child);}}};
  const windows = [], requests = [];
  const context = {
    document: {createElement: () => ({}), getElementById: id => elements[id], querySelectorAll: () => [0,1,2,3].map(() => ({files: []}))},
    screen: {availWidth: 1600, availHeight: 1000},
    Uint8Array, btoa: value => Buffer.from(value, 'binary').toString('base64'),
    window: {open(url, name) {
      if (blocked && windows.length === 2) return null;
      const w = {url, name, location: {href: url}, document: {body: {textContent: ''}},
        closed: false, close() { this.closed = true; }};
      windows.push(w); return w;
    }},
    setTimeout: fn => { fn(); },
    fetch: async (url, options) => {
      requests.push({url, options});
      if (url.startsWith('/api/demo/sample?')) return {ok: true, arrayBuffer: async () => Buffer.from('P6\n512 512\n255\n' + 'x'.repeat(16))};
      return {ok: !failed, json: async () => failed ? {error: 'invalid image'} : options ?
        {run_id: 'run-1', jobs: [0,1,2,3].map(() => ({status: null}))} :
        {state: 'complete', jobs: [0,1,2,3].map(() => ({verification: {passed: true}}))}};
    }
  };
  vm.runInNewContext(source, context);
  await elements['demo-start'].onclick();
  if (blocked) {
    assert(requests.some(r => r.url === '/api/demo/start'), 'blocked popups still start shared jobs');
    assert.equal(elements['demo-links'].children.length, 4, 'four direct client links remain available');
    assert(elements['demo-links'].children.every(link => link.href.includes('demo_run=run-1')));
    assert(windows.every(w => !w.closed));
  } else if (failed) {
    assert.equal(windows.length, 4);
    assert(windows.every(w => !w.closed && w.document.body.textContent.includes('invalid image')));
    assert.equal(elements['demo-message'].textContent, 'invalid image');
  } else {
    assert.equal(windows.length, 4);
    assert.deepEqual(windows.map(w => w.location.href), [0,1,2,3].map(i => `/?demo_slot=${i}&demo_run=run-1`));
    assert.equal(requests.filter(r => r.options?.method === 'POST').length, 1);
    await elements['demo-start'].onclick();
    assert.equal(windows.length, 4, 'repeat run reuses the same four windows');
  }
}
(async () => {
  await scenario(false, false);
  await scenario(true, false);
  await scenario(false, true);
  console.log('PASS: exactly four reusable client windows, visible failure, blocked popup fallback links');
})().catch(e => { console.error(e); process.exitCode = 1; });
