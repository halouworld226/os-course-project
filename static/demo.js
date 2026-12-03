const el = id => document.getElementById(id);
const slotText = new URLSearchParams(location.search).get('slot');
const slot = slotText === null ? null : Number(slotText);
const pictures = new Map();
let jobId = null;
let reading = false;
const names = {tile_dispatched:'派发', tile_committed:'提交成功', worker_exit:'进程退出', tile_requeued:'重新入队'};
async function call(path, options) {
  const r = await fetch(path, options);
  const data = await r.json();
  if (!r.ok) throw Error(data.error);
  return data;
}
async function refresh() {
  if (reading) return;
  reading = true;
  try {
    const data = await call('/api/demo');
    if (data.state === 'idle') {
      el('progress').textContent = '服务已连接，等待主页提交作业';
      return;
    }
    const client = data.jobs[slot];
    if (!client) { el('progress').textContent = '客户端已连接，正在提交图片'; return; }
    const s = client.status;
    if (jobId !== s.job_id) { pictures.clear(); jobId = s.job_id; }
    el('progress').textContent = `${s.state === 'complete' ? '已完成' : s.state === 'failed' ? '处理失败' : '处理中'} · ${s.tile_complete}/${s.tile_total} 块`;
    el('identity').textContent = `客户端 ${slot+1} · ${client.user} · 作业 ${s.job_id}`;
    el('workers').replaceChildren();
    for (let i = 0; i < 4; i++) {
      const w = data.queues.workers.find(w => w.slot === i && w.job_id === s.job_id);
      if (!w) continue;
      const row = document.createElement('div'); row.className = 'worker-row';
      const text = document.createElement('span');
      text.textContent = `进程位置 ${i+1} · ${w?.pid ? 'PID '+w.pid : '正在补进程'} · ${w?.job_id ? '图块 '+w.tile_id+' · 尝试 '+w.attempt_id : '空闲'}`;
      row.append(text);
      el('workers').append(row);
    }
    if (!el('workers').children.length) {
      const pids = [...new Set(s.events.map(event => event.worker_pid))].filter(Boolean);
      const row = document.createElement('div');
      row.className = 'worker-row';
      row.textContent = pids.length ? `本作业参与处理的工作进程 PID：${pids.join('、')}` : '等待工作进程领取图块';
      el('workers').append(row);
    }
    const c = el('canvas'); c.width = s.width; c.height = s.height;
    const ctx = c.getContext('2d');
    const tiles = TileView.tiles(s);
    // Load only a bounded batch each poll; errors are retried on the next poll.
    const missing = tiles.filter(t => t.state === 'complete' && !pictures.has(t.id)).slice(0, 4);
    await Promise.all(missing.map(t => new Promise(resolve => {
      const image = new Image();
      image.onload = () => { pictures.set(t.id, image); resolve(); };
      image.onerror = resolve;
      image.src = `/api/demo/tile?client=${slot}&id=${t.id}`;
    })));
    for (const t of tiles) {
      ctx.fillStyle = t.state === 'running' ? '#ffd66b' : '#dce3ea';
      ctx.fillRect(t.x,t.y,t.width,t.height);
      if (pictures.has(t.id)) ctx.drawImage(pictures.get(t.id),t.x,t.y,t.width,t.height);
      ctx.strokeStyle = t.retried ? '#d63535' : '#ffffff';
      ctx.lineWidth = t.retried ? 3 : 1;
      ctx.strokeRect(t.x,t.y,t.width,t.height);
    }
    const v = client.verification;
    const exits = s.events.filter(e => e.event === 'worker_exit').length;
    el('verification').textContent = v ? `${v.passed ? '校验通过：像素一致，拼图完整，无重复提交。' : '校验失败'} 自动恢复 ${exits} 次。` : exits ? '进程已中断，正在自动恢复。' : '进度达到一半时自动中断并恢复。';
    el('download').hidden = s.state !== 'complete';
    el('download').href = `/api/demo/download?client=${slot}`;
    el('events').replaceChildren();
    for (const e of s.events.slice(-80).reverse()) {
      const row = document.createElement('tr');
      for (const value of [e.tile_id,e.attempt_id,e.worker_pid,names[e.event] || e.event]) {
        const cell = document.createElement('td'); cell.textContent = value; row.append(cell);
      }
      el('events').append(row);
    }
  } catch(e) { el('progress').textContent = '连接失败'; el('error').textContent = e.message; }
  finally { reading = false; }
}
document.title = `客户端 ${slot + 1}`;
el('window-title').textContent = `客户端 ${slot + 1}`;
if (slot === null || !Number.isInteger(slot) || slot < 0 || slot > 3) {
  location.replace('/');
} else {
  refresh(); setInterval(refresh, 500);
}
