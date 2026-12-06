const $ = (selector) => document.querySelector(selector);
const demoSlot = new URLSearchParams(location.search).get('demo_slot');
const demoRun = new URLSearchParams(location.search).get('demo_run');
let demoToken = null;
function assetUrl(path) {
  return demoToken ? `${path}?demo_token=${encodeURIComponent(demoToken)}` : path;
}
let currentUser = null;
let currentTicket = null;
let currentJob = null;
let jobs = [];
let messageTimer;
const tileImages = new Map();
let imageQueue;
let inodeEntries = new Map();

function makeImageQueue() {
  if (imageQueue) imageQueue.cancel();
  imageQueue = TileLoader.create(2, url => new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error('Tile preview unavailable'));
    image.src = url;
  }));
}

function tileImage(ticket, tileId) {
  const key = `${ticket}/${tileId}`;
  // Terminal failures reclaim their on-disk tiles. Keep already cached
  // pixels, but never keep retrying files that no longer exist.
  if (['failed', 'cancelled'].includes(currentJob?.state)) return tileImages.get(key)?.image || null;
  let entry = tileImages.get(key);
  if (!entry) {
    entry = {image: null, pending: false, retryAt: 0};
    tileImages.set(key, entry);
  }
  if (!entry.image && !entry.pending && Date.now() >= entry.retryAt) {
    entry.pending = true;
    const user = currentUser;
    imageQueue.run(assetUrl(`/api/jobs/${ticket}/tiles/${tileId}`)).then(image => {
      entry.image = image;
      entry.pending = false;
      if (currentUser === user && currentJob?.ticket === ticket) drawGrid();
    }).catch(() => {
      entry.pending = false;
      entry.retryAt = Date.now() + 1000;
      setTimeout(() => { if (currentUser === user && currentJob?.ticket === ticket) drawGrid(); }, 1100);
    });
  }
  return entry.image;
}

const eventNames = {tile_dispatched:'派发', tile_committed:'已提交', worker_exit:'进程退出', tile_requeued:'重新入队'};
const stateNames = {processing:'提交中', queued:'等待调度', running:'处理中', complete:'已完成', failed:'失败', cancelled:'已取消'};
const operationNames = {grayscale:'灰度化', invert:'反色'};

function message(text) {
  $('#message').textContent = text;
  $('#message').hidden = false;
  clearTimeout(messageTimer);
  messageTimer = setTimeout(() => { $('#message').hidden = true; }, 6000);
}

async function api(path, options = {}) {
  const headers = demoToken ? {...options.headers, 'X-Demo-Token': demoToken} : options.headers;
  const response = await fetch(path, {...options, headers});
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || '请求失败');
  return value;
}

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function showUser(user) {
  currentTicket = null;
  currentJob = null;
  jobs = [];
  tileImages.clear();
  makeImageQueue();
  $('#preview').removeAttribute('src');
  $('#grid').width = 0;
  $('#preview-wrap').hidden = true;
  $('#heatmap-panel').hidden = true;
  $('#heatmap').replaceChildren();
  $('#download').hidden = true;
  $('#download').removeAttribute('href');
  $('#cancel-job').hidden = true;
  $('#processing').hidden = true;
  $('#empty').hidden = false;
  $('#result-title').textContent = '选择一个作业';
  $('#job-details').textContent = '完成后可以查看图像与图块记录。';
  $('#history').replaceChildren();
  $('#timeline').replaceChildren(node('p', '暂无记录', 'muted small'));
  $('#worker-controls').replaceChildren();
  $('#server-jobs-panel').hidden = true;
  $('#queues-panel').hidden = true;
  $('#inodes-panel').hidden = true;
  currentUser = user;
  $('#demo-panel').hidden = user?.role !== 'admin';
  $('#submit-panel').hidden = demoSlot !== null;
  $('#login').hidden = Boolean(user);
  $('#workspace').hidden = !user;
  $('#identity').replaceChildren();
  if (user) {
    $('#identity').append(node('span', `${user.username} · ${user.role === 'admin' ? '管理员' : '普通用户'}`));
    const logout = node('button', '退出');
    logout.onclick = async () => { await api('/api/logout', {method:'POST'}); currentTicket = null; currentJob = null; showUser(null); };
    if (demoSlot === null) $('#identity').append(logout);
    refresh().catch(error => message(error.message));
  }
}

async function refresh() {
  if (!currentUser) return;
  const user = currentUser;
  const result = await api('/api/jobs');
  if (currentUser !== user) return;
  jobs = result.jobs.reverse();
  const list = $('#jobs');
  list.replaceChildren();
  if (!jobs.length) list.append(node('p', '暂无作业', 'muted small'));
  jobs.forEach(job => {
    const button = node('button', undefined, `job${job.ticket === currentTicket ? ' active' : ''}`);
    button.append(node('strong', `${operationNames[job.operation]}${job.fault_requested ? ' · 故障演示' : ''}`));
    button.append(node('span', stateNames[job.state] || job.state, `state ${job.state}`));
    button.append(node('small', `${job.owner} · ${job.priority === 'high' ? '高优先级' : '普通优先级'}`));
    button.append(node('small', job.job_id || job.ticket.slice(0, 8)));
    button.onclick = () => selectJob(job.ticket);
    list.append(button);
  });
  if (currentTicket) {
    const job = jobs.find(item => item.ticket === currentTicket);
    if (job) renderJob(job);
  } else if (jobs.length) selectJob(jobs[0].ticket);
  $('#server-jobs-panel').hidden = currentUser.role !== 'admin';
  $('#queues-panel').hidden = currentUser.role !== 'admin';
  if (currentUser.role === 'admin') {
    const active = await api('/api/active');
    if (currentUser !== user) return;
    const body = $('#server-jobs');
    body.replaceChildren();
    (active.jobs || []).forEach(job => {
      const row = node('tr');
      [job.job_id, job.priority === 'high' ? '高' : '普通', stateNames[job.state] || job.state,
        `${job.tile_complete}/${job.tile_total}`].forEach(value => row.append(node('td', value)));
      body.append(row);
    });
    if (!active.jobs?.length) {
      const row = node('tr');
      const cell = node('td', active.persistent_service === false ? '连接常驻 TCP 服务后可查看全局作业。' : '暂无作业');
      cell.colSpan = 4;
      row.append(cell);
      body.append(row);
    }
    const queues = await api('/api/queues');
    if (currentUser !== user) return;
    ['high', 'normal'].forEach(priority => {
      const entries = queues[`${priority}_queue`] || [];
      $(`#${priority}-count`).textContent = `(${entries.length})`;
      const list = $(`#${priority}-queue`);
      list.replaceChildren();
      entries.slice(0, 50).forEach(tile => list.append(node('li', `${tile.job_id} / 图块 ${tile.tile_id}`)));
      if (!entries.length) list.append(node('li', queues.persistent_service === false ? 'TCP 模式可查看实时队列' : '队列为空', 'muted'));
      if (entries.length > 50) list.append(node('li', `另有 ${entries.length - 50} 块`, 'muted'));
    });
    const workers = $('#global-workers');
    workers.replaceChildren();
    (queues.workers || []).forEach(worker => {
      const row = node('div', undefined, 'worker-row');
      const busy = Boolean(worker.job_id);
      row.append(node('span', `PID ${worker.pid} · ${busy ? `${worker.job_id} / 图块 ${worker.tile_id} / 尝试 ${worker.attempt_id}` : '空闲'}`));
      if (busy) row.append(killButton(worker.pid));
      workers.append(row);
    });
    try {
      const inodes = await api('/api/inodes');
      if (currentUser === user) renderInodes(inodes);
    } catch (error) { $('#inode-summary').textContent = `inode 状态读取失败：${error.message}`; }
  }
}

function renderInodes(data) {
  $('#inodes-panel').hidden = false;
  $('#inode-summary').textContent = `${data.used} / ${data.total} 已用 · ${data.free_blocks} 个空闲数据块`;
  inodeEntries = new Map(data.inodes.map(entry => [entry.id, entry]));
  const canvas = $('#inode-map');
  const ctx = canvas.getContext('2d');
  const columns = 128, cell = 8;
  canvas.height = Math.ceil(data.total / columns) * cell;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  for (let id = 0; id < data.total; id++) {
    const inode = inodeEntries.get(id);
    ctx.fillStyle = inode?.kind === 2 ? '#23547c' : inode ? '#19a59b' : '#e1e8ec';
    ctx.fillRect((id % columns) * cell, Math.floor(id / columns) * cell, cell - 1, cell - 1);
  }
}

$('#inode-map').onmousemove = event => {
  const canvas = $('#inode-map');
  const rect = canvas.getBoundingClientRect();
  const x = Math.floor((event.clientX - rect.left) * canvas.width / rect.width / 8);
  const y = Math.floor((event.clientY - rect.top) * canvas.height / rect.height / 8);
  const id = y * 128 + x;
  const inode = inodeEntries.get(id);
  canvas.title = inode ? `inode ${id} · ${inode.kind === 2 ? '目录' : '文件'} · 父 inode ${inode.parent} · ${inode.size} 字节` : `inode ${id} · 空闲`;
};

function killButton(pid) {
  const button = node('button', `终止 PID ${pid}`, 'secondary');
  button.onclick = async () => {
    button.disabled = true;
    try { await api(`/api/workers/${pid}/terminate`, {method:'POST'}); message(`已请求终止 PID ${pid}`); await refresh(); }
    catch (error) { message(error.message); }
    finally { button.disabled = false; }
  };
  return button;
}

function selectJob(ticket) {
  makeImageQueue();
  tileImages.clear();
  currentTicket = ticket;
  currentJob = null;
  $('#tile-select').value = '';
  refresh().catch(error => message(error.message));
}

$('#cancel-job').onclick = async () => {
  const job = currentJob;
  const user = currentUser;
  if (!job || !window.confirm('取消此作业并清理它的图块？')) return;
  $('#cancel-job').disabled = true;
  try {
    const updated = await api('/api/jobs/' + job.ticket + '/cancel', {method: 'POST'});
    if (currentUser === user && currentTicket === job.ticket) renderJob(updated);
  } catch (error) {
    if (currentUser === user) message(error.message);
  } finally {
    $('#cancel-job').disabled = false;
    if (currentUser === user) refresh().catch(error => message(error.message));
  }
};

function renderJob(job) {
  const changed = !currentJob || currentJob.state !== job.state || currentJob.ticket !== job.ticket || currentJob.status?.events?.length !== job.status?.events?.length;
  if (['failed', 'cancelled'].includes(job.state) && currentJob?.state !== job.state) makeImageQueue();
  currentJob = job;
  $('#result-title').textContent = `${operationNames[job.operation]} · ${stateNames[job.state] || job.state}`;
  const status = job.status;
  $('#job-details').textContent = job.error || (status ? `${job.owner} · ${job.job_id} · ${status.tile_complete}/${status.tile_total} 块已提交` : `${job.owner} · 提交处理中`);
  $('#processing').hidden = !['processing','queued','running'].includes(job.state);
  $('#empty').hidden = ['processing','queued','running','complete'].includes(job.state);
  $('#cancel-job').hidden = demoSlot !== null || !job.job_id || !['queued', 'running'].includes(job.state);
  $('#empty').textContent = job.state === 'cancelled' ? '作业已取消，临时文件已清理。' : '上传图片，或从左侧选择已完成的作业。';
  $('#preview-wrap').hidden = !status || job.state === 'cancelled';
  $('#heatmap-panel').hidden = !status || job.state === 'cancelled';
  $('#download').hidden = job.state !== 'complete';
  if (!changed) return;
  const select = $('#tile-select');
  const previousTile = select.value;
  select.replaceChildren(node('option', '全部图块'));
  select.firstChild.value = '';
  if (status) {
    const ids = TileView.tiles(status).map(tile => tile.id);
    ids.forEach(id => { const option = node('option', `图块 ${id}`); option.value = id; select.append(option); });
    if (ids.map(String).includes(previousTile)) select.value = previousTile;
  }
  if (job.state === 'complete') {
    const base = `/api/jobs/${job.ticket}`;
    $('#preview').onload = drawGrid;
    $('#preview').src = assetUrl(`${base}/preview`);
    $('#download').href = assetUrl(`${base}/download`);
  }
  renderHistory();
  renderTimeline();
  renderHeatmap();
}

function renderHeatmap() {
  const heatmap = $('#heatmap');
  heatmap.replaceChildren();
  const status = currentJob?.status;
  if (!status) return;
  const tiles = TileView.tiles(status);
  const events = status.events || [];
  const dispatched = events.filter(event => event.event === 'tile_dispatched');
  const pids = [...new Set(dispatched.map(event => event.worker_pid))];
  const durations = dispatched.map(start => {
    const end = events.find(event => event.tile_id === start.tile_id && event.attempt_id === start.attempt_id &&
      event.worker_pid === start.worker_pid && ['tile_committed','worker_exit'].includes(event.event));
    return end ? Math.max(1, end.timestamp_ms - start.timestamp_ms) : 0;
  });
  const maxDuration = Math.max(1, ...durations);
  heatmap.style.gridTemplateColumns = `repeat(${Math.ceil(status.width / 64)}, minmax(0, 1fr))`;
  tiles.forEach(tile => {
    const attempts = dispatched.filter(event => event.tile_id === tile.id);
    const last = attempts[attempts.length - 1];
    const cell = node('div', undefined, 'heatmap-cell');
    if (last) {
      const index = dispatched.indexOf(last);
      const duration = durations[index];
      const hue = [175, 211, 263, 35, 320, 105][pids.indexOf(last.worker_pid) % 6];
      const lightness = duration ? 82 - Math.round(42 * duration / maxDuration) : 76;
      cell.style.background = `hsl(${hue} 65% ${lightness}%)`;
      cell.title = `图块 ${tile.id} (${tile.x}, ${tile.y})，${tile.width}×${tile.height}\n状态：${tile.state}\n最后执行 PID：${last.worker_pid}\n最后一次耗时：${duration ? `${duration} ms` : '处理中'}\n尝试次数：${attempts.length}${tile.retried ? '\n发生过重试' : ''}`;
    } else cell.title = `图块 ${tile.id} (${tile.x}, ${tile.y})，${tile.width}×${tile.height}\n等待分配`;
    heatmap.append(cell);
  });
  $('#heatmap-legend').textContent = `共 ${tiles.length} 块 · ${pids.length} 个参与进程 · 同色表示同一 PID，颜色越深表示处理越久`;
}

function renderHistory() {
  const body = $('#history');
  body.replaceChildren();
  const tile = $('#tile-select').value;
  const events = currentJob?.status?.events || [];
  events.filter(event => tile === '' || String(event.tile_id) === tile).forEach(event => {
    const row = node('tr');
    [event.tile_id, event.attempt_id, event.worker_pid, eventNames[event.event] || event.event,
      new Date(event.timestamp_ms).toLocaleTimeString('zh-CN', {hour12:false}) + '.' + String(event.timestamp_ms % 1000).padStart(3,'0')]
      .forEach(value => row.append(node('td', value)));
    body.append(row);
  });
  drawGrid();
}

function drawGrid() {
  const image = $('#preview');
  const canvas = $('#grid');
  const status = currentJob?.status;
  if (!status) return;
  const allTiles = TileView.tiles(status);
  canvas.width = status.width;
  canvas.height = status.height;
  if (!canvas.width || !canvas.height) return;
  const context = canvas.getContext('2d');
  context.fillStyle = '#e7eff2';
  context.fillRect(0, 0, canvas.width, canvas.height);
  allTiles.forEach(tile => {
    context.fillStyle = tile.state === 'running' ? '#f6cc76' : tile.state === 'complete' ? '#c9e5da' : '#e7eff2';
    context.fillRect(tile.x, tile.y, tile.width, tile.height);
  });
  if (currentJob.state === 'complete' && image.complete && image.naturalWidth && image.src.includes(currentJob.ticket)) {
    context.drawImage(image, 0, 0);
  } else {
    const ticket = currentJob.ticket;
    status.events.filter(event => event.event === 'tile_committed').forEach(tile => {
      const bitmap = tileImage(ticket, tile.tile_id);
      if (bitmap?.complete && bitmap.naturalWidth) context.drawImage(bitmap, tile.x, tile.y);
    });
  }
  const selected = $('#tile-select').value;
  allTiles.forEach(tile => {
    context.strokeStyle = tile.retried ? '#b53249' : 'rgba(25,116,101,.55)';
    context.lineWidth = tile.retried ? Math.max(2, canvas.width / 400) : Math.max(1, canvas.width / 800);
    context.strokeRect(tile.x + .5, tile.y + .5, tile.width - 1, tile.height - 1);
    if (tile.state !== 'complete' && tile.width > 18 && tile.height > 18) {
      context.fillStyle = '#344a54';
      context.font = '12px sans-serif';
      context.fillText(String(tile.id), tile.x + 5, tile.y + 16);
    }
    if (String(tile.id) === selected) {
      context.fillStyle = 'rgba(246,181,67,.35)';
      context.fillRect(tile.x, tile.y, tile.width, tile.height);
    }
  });
}

$('#grid').onclick = event => {
  const canvas = $('#grid');
  const rect = canvas.getBoundingClientRect();
  const x = (event.clientX - rect.left) * canvas.width / rect.width;
  const y = (event.clientY - rect.top) * canvas.height / rect.height;
  const tile = TileView.tiles(currentJob?.status).find(item => x >= item.x && x < item.x + item.width && y >= item.y && y < item.y + item.height);
  if (tile) { $('#tile-select').value = tile.id; renderHistory(); }
};

function renderTimeline() {
  const timeline = $('#timeline');
  timeline.replaceChildren();
  const events = currentJob?.status?.events || [];
  const controls = $('#worker-controls');
  controls.replaceChildren();
  if (currentUser?.role === 'admin' && ['queued', 'running'].includes(currentJob?.state)) {
    const busy = events.filter(event => event.event === 'tile_dispatched' && !events.some(end =>
      end.worker_pid === event.worker_pid && end.tile_id === event.tile_id && end.attempt_id === event.attempt_id && ['tile_committed','worker_exit'].includes(end.event)));
    [...new Set(busy.map(event => event.worker_pid))].forEach(pid => {
      controls.append(killButton(pid));
    });
  }
  if (!events.length) { timeline.append(node('p', '暂无记录', 'muted small')); return; }
  const start = Math.min(...events.map(event => event.timestamp_ms));
  const duration = Math.max(1, Math.max(...events.map(event => event.timestamp_ms)) - start);
  const pids = [...new Set(events.map(event => event.worker_pid))];
  pids.forEach(pid => {
    const row = node('div', undefined, 'time-row');
    row.append(node('span', `PID ${pid}`, 'pid'));
    const track = node('div', undefined, 'track');
    events.filter(event => event.worker_pid === pid && event.event === 'tile_dispatched').forEach(dispatched => {
      const end = events.find(event => event.worker_pid === pid && event.tile_id === dispatched.tile_id && event.attempt_id === dispatched.attempt_id && ['tile_committed','worker_exit'].includes(event.event));
      const bar = node('div', undefined, `bar${dispatched.attempt_id > 1 ? ' retry' : ''}`);
      bar.style.left = `${(dispatched.timestamp_ms - start) / duration * 98}%`;
      bar.style.width = `${Math.max(.5, ((end?.timestamp_ms || dispatched.timestamp_ms) - dispatched.timestamp_ms) / duration * 98)}%`;
      bar.title = `图块 ${dispatched.tile_id}，尝试 ${dispatched.attempt_id}，${end ? end.timestamp_ms - dispatched.timestamp_ms : '?'} ms`;
      track.append(bar);
    });
    row.append(track);
    timeline.append(row);
  });
}

$('#login-form').onsubmit = async event => {
  event.preventDefault();
  try { showUser(await api('/api/login', {method:'POST', body:JSON.stringify(Object.fromEntries(new FormData(event.target)))})); }
  catch (error) { message(error.message); }
};
$('#submit-form').onsubmit = async event => {
  event.preventDefault();
  const form = event.target;
  const files = [...form.elements.namedItem('image').files];
  if (!files.length || files.length > 8 || files.some(file => file.size > 16 * 1024 * 1024)) {
    message('请选择 1–8 张 PPM 图片，每张不超过 16 MiB'); return;
  }
  const button = form.querySelector('button');
  button.disabled = true;
  try {
    let accepted = 0;
    const errors = [];
    for (const file of files) {
      try {
        const job = await api(`/api/jobs?operation=${form.elements.namedItem('operation').value}&priority=${form.elements.namedItem('priority').value}&fault=${form.elements.namedItem('fault').checked ? 1 : 0}`, {method:'POST', body:await file.arrayBuffer()});
        if (!accepted) { currentTicket = job.ticket; currentJob = null; }
        accepted++;
      } catch (error) { errors.push(`${file.name}: ${error.message}`); }
    }
    await refresh();
    message(`${accepted}/${files.length} 张已提交${errors.length ? `；${errors.join('；')}` : ''}`);
  } catch (error) { message(error.message); }
  finally { button.disabled = false; }
};
$('#refresh').onclick = () => refresh().catch(error => message(error.message));
$('#tile-select').onchange = renderHistory;
setInterval(() => { if (currentUser) refresh().catch(error => message(error.message)); }, 2000);
async function initialize() {
  if (demoSlot === null) {
    api('/api/me').then(showUser).catch(() => showUser(null));
    return;
  }
  const slot = Number(demoSlot);
  if (!Number.isInteger(slot) || slot < 0 || slot > 3) {
    message('客户端编号无效。');
    return;
  }
  document.title = `客户端 ${slot + 1} · 并行图像实验台`;
  $('#login').hidden = true;
  const username = ['alice', 'bob', 'alice', 'bob'][slot];
  while (true) {
    try {
      const response = await fetch(`/api/demo/client-login?slot=${slot}&run=${encodeURIComponent(demoRun || '')}`, {
        method: 'POST', body: JSON.stringify({username, password: 'demo123'})
      });
      if (response.status === 409) {
        await new Promise(resolve => setTimeout(resolve, 500));
        continue;
      }
      const client = await response.json();
      if (!response.ok) throw Error(client.error || '客户端登录失败');
      demoToken = client.token;
      if (!(await api('/api/jobs')).jobs.length) {
        const sourceResponse = await fetch('/api/demo/source', {headers: {'X-Demo-Token': demoToken}});
        if (!sourceResponse.ok) throw Error('客户端图片加载失败');
        await api('/api/jobs', {method: 'POST', body: await sourceResponse.arrayBuffer()});
      }
      showUser(client);
      return;
    } catch (error) {
      message(error.message);
      return;
    }
  }
}
initialize();
