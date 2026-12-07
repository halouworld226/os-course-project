const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const context = {};
vm.runInNewContext(fs.readFileSync('static/app.js', 'utf8').split('const $ =')[0], context);
assert.equal(typeof context.executionAttempts, 'function', 'real execution mapper exists');
const job = {ticket:'one', status:{events:[
 {event:'tile_dispatched',tile_id:1,attempt_id:1,worker_pid:20,timestamp_ms:100},
 {event:'worker_exit',tile_id:1,attempt_id:1,worker_pid:20,timestamp_ms:150},
 {event:'tile_requeued',tile_id:1,attempt_id:1,worker_pid:20,timestamp_ms:151},
 {event:'tile_dispatched',tile_id:1,attempt_id:2,worker_pid:21,timestamp_ms:160},
 {event:'tile_committed',tile_id:1,attempt_id:2,worker_pid:21,timestamp_ms:220}
]}};
const attempts = context.executionAttempts(job, 300);
assert.equal(attempts.length, 2);
assert.equal(attempts[0].duration, 50);
assert.equal(attempts[0].end.event, 'worker_exit');
assert.equal(attempts[1].duration, 60);
assert.equal(context.executionAttempts({status:{events:[job.status.events[0]]}},300)[0].duration,200);
assert.equal(context.workerColor(20,[20,21,22,23]), '#2563eb');
assert.notEqual(context.workerColor(20,[20,21]),context.workerColor(21,[20,21]));
assert.equal(context.durationScale(100,[100,100]),0.5, 'equal times share midpoint');
assert(Math.abs(context.durationScale(101,[100,101])-context.durationScale(100,[100,101])) < .02,'near equal times cannot exaggerate contrast');
assert(context.durationScale(500,[0,1000]) > context.durationScale(100,[0,1000]));
console.log('PASS: actual attempt pairing, live duration, stable PID palette, honest continuous scale');

assert.equal(typeof context.workerSlots, 'function', 'worker slot mapper exists');
const snapshot = {slots:[{slot:0,pid:101},{slot:1,pid:102},{slot:2,pid:103},{slot:3,pid:104}],
 workers:[{slot:2,pid:103,job_id:'busy-job',tile_id:7,attempt_id:1}]};
const cards = context.workerSlots(snapshot);
assert.equal(cards.length, 4);
assert.deepEqual(Array.from(cards,card => card.pid),[101,102,103,104], 'idle PID remains in its actual slot');
assert.equal(cards[0].job_id,undefined);
assert.equal(cards[2].job_id,'busy-job');
assert.equal(context.workerSlots({slots:[{slot:1,pid:20},{slot:0,pid:10}],workers:[]})[0].pid,10,'slot order remains stable');
assert.equal(context.workerSlots({slots:[{slot:0,pid:200}],workers:[{slot:0,pid:100,job_id:'stale'}]})[0].job_id,undefined,'replacement PID cannot inherit old busy state');
assert.equal(context.workerSlots({slots:[{slot:0,pid:10},{slot:1,pid:20}],workers:[]}).length,2,'configured worker count is respected');
assert.equal(context.workerSlots({workers:[]}).length,4,'fallback is four slots');
console.log('PASS: true idle PIDs, stable slots, configured worker count and PID replacement');

const historyPids = [10,20,30,40,50];
assert.equal(new Set(historyPids.map(pid => context.workerColor(pid,historyPids))).size,5,'replacement PID must not alias a historical worker');
assert.equal(new Set(Array.from({length:10},(_,index) => context.workerColor(index,Array.from({length:10},(_,i)=>i)))).size,10,'longer PID histories keep distinct fixed colors');
console.log('PASS: replacement and historical worker PID colors stay distinct');

for (const state of ['cancelled','failed']) {
  const unfinished = context.executionAttempts({state,status:{events:[job.status.events[0]]}},9999)[0];
  assert.equal(unfinished.duration,0, 'terminal missing end must not invent a live duration');
  assert.equal(unfinished.terminal,true);
  assert.equal(unfinished.end,undefined,'no fabricated terminal event');
}
assert.equal(context.executionAttempts({state:'running',status:{events:[job.status.events[0]]}},300)[0].terminal,false);
console.log('PASS: terminal jobs with unrecorded ends stop live elapsed estimates');
