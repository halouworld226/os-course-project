// Derive views only from recorded dispatch and completion/exit events.
function executionAttempts(job, now = Date.now()) {
  const events = job.status?.events || [];
  return events.filter(event => event.event === 'tile_dispatched').map(start => {
    const end = events.find(event => event.tile_id === start.tile_id && event.attempt_id === start.attempt_id &&
      event.worker_pid === start.worker_pid && event.timestamp_ms >= start.timestamp_ms &&
      ['tile_committed', 'worker_exit'].includes(event.event));
    const terminal = !end && ['cancelled','failed'].includes(job.state);
    return {job, start, end, terminal, duration: terminal ? 0 : Math.max(0, (end?.timestamp_ms ?? now) - start.timestamp_ms)};
  });
}
function workerColor(pid, pids) {
  const index = Math.max(0, pids.indexOf(pid));
  const palette = ['#2563eb', '#c75b08', '#9333ea', '#008577', '#bf2766', '#797000', '#75462b', '#486273'];
  return palette[index] || `hsl(${(index * 137.508) % 360} 68% 40%)`;
}
function durationScale(value, values) {
  const min = Math.min(...values), max = Math.max(...values);
  const span = Math.max(max - min, max, 100);
  return Math.max(0, Math.min(1, .5 + (value - (min + max) / 2) / span));
}
function workerSlots(queues) {
  const workers = queues.workers || [];
  const slots = queues.slots?.length ? [...queues.slots].sort((a,b) => a.slot-b.slot)
    : Array.from({length:4}, (_,slot) => ({slot,pid:0}));
  return slots.map(slot => ({...slot, ...workers.find(worker => worker.slot === slot.slot && (!slot.pid || worker.pid === slot.pid))}));
}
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
let showSource = false;
let jobs = [];
let messageTimer;
const tileImages = new Map();
let imageQueue;
let inodeEntries = new Map();
let inodeData = null;
let inodeSnapshot = '';
let selectedInodeId = 0;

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
  $('#source-preview').removeAttribute('src');
  showSource = false;
  $('#compare-image').hidden = true;
  $('#compare-image').disabled = true;
  $('#compare-image').textContent = '查看原图';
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
  $('#shared-timeline-panel').hidden = true;
  $('#inodes-panel').hidden = true;
  inodeSnapshot = '';
  inodeData = null;
  selectedInodeId = 0;
  currentUser = user;
  $('#demo-panel').hidden = user?.role !== 'admin';
  $('#submit-panel').hidden = false;
  $('#login').hidden = Boolean(user);
  $('#workspace').hidden = !user;
  $('#identity').replaceChildren();
  if (user) {
    $('#identity').append(node('span', `${user.username} · ${user.role === 'admin' ? '管理员' : '普通用户'}`));
    const logout = node('button', '退出');
    logout.onclick = async () => {
      await api('/api/logout', {method:'POST'});
      demoToken = null;
      currentTicket = null;
      currentJob = null;
      showUser(null);
    };
    $('#identity').append(logout);
    refresh().catch(error => message(error.message));
    if (user.role === 'admin') api('/api/demo/settings').then(settings => {
      if (currentUser === user) $('#demo-speed').value = String(settings.delay_ms);
    }).catch(error => message(error.message));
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
  $('#shared-timeline-panel').hidden = currentUser.role !== 'admin';
  if (currentUser.role === 'admin') {
    $('#inodes-panel').hidden = false;
    try {
      const inodes = await api('/api/inodes');
      if (currentUser === user) renderInodes(inodes);
    } catch (error) {
      if (currentUser === user) $('#inode-summary').textContent = `inode 状态读取失败：${error.message}`;
    }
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
      entries.slice(0, 4).forEach(tile => list.append(node('li', `${tile.job_id} / 图块 ${tile.tile_id}`)));
      if (!entries.length) list.append(node('li', queues.persistent_service === false ? 'TCP 模式可查看实时队列' : '队列为空', 'muted'));
      if (entries.length > 4) list.append(node('li', `另有 ${entries.length - 4} 块`, 'muted'));
    });
    const workers = $('#global-workers');
    workers.replaceChildren();
    workerSlots(queues).forEach(worker => {
      const row = node('div', undefined, 'worker-card');
      const job = worker && jobs.find(item => item.job_id === worker.job_id);
      row.append(node('strong', `工作进程 ${worker.slot + 1} · ${worker.pid ? `PID ${worker.pid}` : '等待进程'}`));
      row.append(node('div', worker?.job_id ? `${job?.owner || '未知用户'} · ${job?.priority === 'high' ? '高优先级' : '普通优先级'}` : '空闲 / 等待进程'));
      row.append(node('div', worker?.job_id ? `${worker.job_id} / 图块 ${worker.tile_id} / 尝试 ${worker.attempt_id}` : '暂无执行图块', 'small'));
      if (worker?.job_id) row.append(killButton(worker.pid));
      workers.append(row);
    });
    renderTimeline($('#shared-timeline'), jobs);

  }
}

function renderInodes(data) {
  const snapshot = JSON.stringify(data);
  if (snapshot === inodeSnapshot) return;
  inodeSnapshot = snapshot;
  inodeData = data;
  inodeEntries = new Map(data.inodes.map(entry => [entry.id, entry]));
  if (!inodeEntries.has(selectedInodeId)) selectedInodeId = 0;
  const usedBlocks = data.data_blocks - data.free_blocks;
  $('#inode-summary').textContent = `${Math.round(data.capacity / 1048576)} MiB 磁盘镜像`;
  $('#inode-usage').textContent = `${data.used} / ${data.total}（${(data.used / data.total * 100).toFixed(1)}%）`;
  $('#block-usage').textContent = `${usedBlocks} / ${data.data_blocks}（${(usedBlocks / data.data_blocks * 100).toFixed(1)}%）`;
  $('#inode-progress').value = data.used / data.total * 100;
  $('#block-progress').value = usedBlocks / data.data_blocks * 100;
  const layout = $('#fs-layout');
  layout.replaceChildren();
  [['超级块', `${data.super_bytes / 1024} KiB`, 'super'], ['元数据 A', `${Math.round(data.bank_bytes / 1024)} KiB`, 'bank'],
   ['元数据 B', `${Math.round(data.bank_bytes / 1024)} KiB`, 'bank'], ['数据区', `${(data.data_blocks * data.block_bytes / 1048576).toFixed(1)} MiB`, 'data']]
    .forEach(([label, size, kind]) => {
      const part = node('div', undefined, `fs-layout-part ${kind}`);
      part.append(node('strong', label), node('span', size));
      layout.append(part);
    });
  renderInodeTree();
  selectInode(selectedInodeId);
}

function inodePath(entry) {
  if (!entry || entry.id === 0) return '/';
  const parent = inodeEntries.get(entry.parent);
  return `${inodePath(parent).replace(/\/$/, '')}/${entry.name}`;
}

function renderInodeTree() {
  const tree = $('#fs-tree');
  const open = new Set([...tree.querySelectorAll('details[open]')].map(item => Number(item.dataset.inode)));
  const children = new Map();
  inodeEntries.forEach(entry => {
    if (entry.id === 0) return;
    if (!children.has(entry.parent)) children.set(entry.parent, []);
    children.get(entry.parent).push(entry);
  });
  function branch(entry) {
    const label = entry.id === 0 ? '/' : entry.name;
    if (entry.kind !== 2) {
      const file = node('button', label, 'fs-entry');
      file.type = 'button';
      file.dataset.inodeTarget = entry.id;
      file.onclick = () => selectInode(entry.id);
      return file;
    }
    const folder = node('details');
    folder.dataset.inode = entry.id;
    folder.open = open.has(entry.id) || entry.id === 0 || entry.name === 'jobs';
    const heading = node('summary', label);
    heading.dataset.inodeTarget = entry.id;
    heading.onclick = () => selectInode(entry.id);
    folder.append(heading);
    (children.get(entry.id) || []).sort((a, b) => b.kind - a.kind || a.name.localeCompare(b.name))
      .forEach(child => folder.append(branch(child)));
    return folder;
  }
  tree.replaceChildren(branch(inodeEntries.get(0)));
}

function selectInode(id) {
  const entry = inodeEntries.get(id);
  if (!entry) return;
  selectedInodeId = id;
  $('#fs-tree').querySelectorAll('.active').forEach(item => item.classList.remove('active'));
  $('#fs-tree').querySelectorAll('[data-inode-target]').forEach(item => {
    if (Number(item.dataset.inodeTarget) === id) item.classList.add('active');
  });
  const detail = $('#fs-detail');
  detail.replaceChildren();
  const facts = [['路径', inodePath(entry)], ['inode', entry.id], ['类型', entry.kind === 2 ? '目录' : '文件'],
    ['父 inode', entry.id === 0 ? '—' : entry.parent]];
  if (entry.kind === 2) {
    const pending = [entry.id];
    let files = 0, bytes = 0, blocks = 0;
    while (pending.length) {
      const parent = pending.pop();
      inodeEntries.forEach(child => {
        if (child.id === parent || child.parent !== parent) return;
        if (child.kind === 2) pending.push(child.id);
        else { files++; bytes += child.size; blocks += child.blocks; }
      });
    }
    facts.push(['包含文件', files], ['文件总大小', `${bytes} 字节`], ['占用数据块', blocks]);
  } else facts.push(['大小', `${entry.size} 字节`], ['数据块', entry.blocks]);
  facts
    .forEach(([label, value]) => detail.append(node('dt', label), node('dd', value)));
  drawInodeMap();
}

function drawInodeMap() {
  if (!inodeData) return;
  const canvas = $('#inode-map');
  const ctx = canvas.getContext('2d');
  const columns = 128, cell = 8;
  const limit = $('#inode-range').value === 'all' ? inodeData.total : Math.min(inodeData.total, Math.max(128, Math.max(...inodeEntries.keys()) + 1));
  canvas.height = Math.ceil(limit / columns) * cell;
  $('#inode-map-summary').textContent = `显示 0–${limit - 1} · 已用 ${inodeData.used} / ${inodeData.total}`;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  for (let id = 0; id < limit; id++) {
    const inode = inodeEntries.get(id);
    ctx.fillStyle = inode?.kind === 2 ? '#23547c' : inode ? '#19a59b' : '#e1e8ec';
    ctx.fillRect((id % columns) * cell, Math.floor(id / columns) * cell, cell - 1, cell - 1);
  }
  ctx.strokeStyle = '#b33d48';
  ctx.lineWidth = 2;
  ctx.strokeRect((selectedInodeId % columns) * cell, Math.floor(selectedInodeId / columns) * cell, cell - 1, cell - 1);
}

$('#inode-range').onchange = drawInodeMap;

$('#inode-map').onmousemove = event => {
  const canvas = $('#inode-map');
  const rect = canvas.getBoundingClientRect();
  const x = Math.floor((event.clientX - rect.left) * canvas.width / rect.width / 8);
  const y = Math.floor((event.clientY - rect.top) * canvas.height / rect.height / 8);
  const id = y * 128 + x;
  const inode = inodeEntries.get(id);
  canvas.title = inode ? `inode ${id} · ${inode.kind === 2 ? '目录' : '文件'} · 父 inode ${inode.parent} · ${inode.size} 字节` : `inode ${id} · 空闲`;
};
$('#inode-map').onclick = event => {
  const canvas = $('#inode-map');
  const rect = canvas.getBoundingClientRect();
  const x = Math.floor((event.clientX - rect.left) * canvas.width / rect.width / 8);
  const y = Math.floor((event.clientY - rect.top) * canvas.height / rect.height / 8);
  selectInode(y * 128 + x);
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
  if (currentJob?.ticket !== job.ticket || job.state !== 'complete') showSource = false;
  if (['failed', 'cancelled'].includes(job.state) && currentJob?.state !== job.state) makeImageQueue();
  currentJob = job;
  $('#result-title').textContent = `${operationNames[job.operation]} · ${stateNames[job.state] || job.state}`;
  const status = job.status;
  $('#job-details').textContent = job.error || (status ? `${job.owner} · ${job.job_id} · ${status.tile_complete}/${status.tile_total} 块已提交` : `${job.owner} · 提交处理中`);
  $('#processing').hidden = !['processing','queued','running'].includes(job.state);
  $('#empty').hidden = ['processing','queued','running','complete'].includes(job.state);
  $('#cancel-job').hidden = job.ticket.startsWith('demo-') || !job.job_id || !['queued', 'running'].includes(job.state);
  $('#empty').textContent = job.state === 'cancelled' ? '作业已取消，临时文件已清理。' : '上传图片，或从左侧选择已完成的作业。';
  $('#preview-wrap').hidden = !status || job.state === 'cancelled';
  $('#heatmap-panel').hidden = !status || job.state === 'cancelled';
  $('#download').hidden = job.state !== 'complete';
  $('#compare-image').hidden = job.state !== 'complete';
  $('#compare-image').textContent = showSource ? '查看处理结果' : '查看原图';
  if (!changed) {
    if (job.state === 'running') { renderTimeline(); renderHeatmap(); }
    return;
  }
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
    const source = $('#source-preview');
    const compare = $('#compare-image');
    compare.disabled = true;
    source.onload = () => {
      if (currentJob?.ticket === job.ticket) { compare.disabled = false; drawGrid(); }
    };
    source.onerror = () => { if (currentJob?.ticket === job.ticket) message('原图加载失败'); };
    source.src = assetUrl(`${base}/source`);
    $('#download').href = assetUrl(`${base}/download`);
  }
  renderHistory();
  renderTimeline();
  renderHeatmap();
}

function selectTile(id) {
  $('#tile-select').value = String(id);
  renderHistory();
  renderHeatmap();
  renderTimeline();
  if (currentUser?.role === 'admin') renderTimeline($('#shared-timeline'), jobs);
}

function renderHeatmap() {
  const heatmap = $('#heatmap');
  heatmap.replaceChildren();
  const status = currentJob?.status;
  if (!status) return;
  const workerMode = $('#heatmap-mode').value === 'worker';
  const tiles = TileView.tiles(status);
  const attempts = executionAttempts(currentJob);
  const pids = [...new Set(attempts.map(item => item.start.worker_pid))].sort((a,b) => a-b);
  const durations = attempts.filter(item => !item.terminal).map(item => item.duration);
  const min = Math.min(...durations), max = Math.max(...durations);
  setInfoTip($('#heatmap-info'), workerMode
    ? '固定蓝、橙、紫、青色区分 PID；颜色不随耗时变化。红框和 retry 标记表示重试，点击查看实际事件。'
    : '连续浅蓝至深蓝表示当前或最后一次尝试耗时；近似耗时保持近似颜色，点击查看实际事件。');
  heatmap.style.gridTemplateColumns = `repeat(${Math.ceil(status.width / 64)}, minmax(0, 1fr))`;
  tiles.forEach(tile => {
    const runs = attempts.filter(item => item.start.tile_id === tile.id);
    const last = runs[runs.length - 1];
    const retries = Math.max(0, runs.length - 1);
    const cell = node('button', tile.retried ? `retry x${retries}` : '', `heatmap-cell${tile.retried ? ' retried' : ''}${String(tile.id) === $('#tile-select').value ? ' selected' : ''}`);
    cell.type = 'button';
    if (last && !last.terminal && tile.state !== 'waiting') cell.style.background = workerMode ? workerColor(last.start.worker_pid, pids)
      : `hsl(213 75% ${94 - durationScale(last.duration, durations) * 63}%)`;
    cell.title = `图块 ${tile.id} (${tile.x}, ${tile.y}) · ${tile.width}×${tile.height}\n状态 ${tile.state} · PID ${last?.start.worker_pid ?? '未分配'}\n耗时 ${last?.terminal ? `${stateNames[currentJob.state]}；结束时间未记录` : last ? last.duration + ' ms' : '—'}${tile.state === 'running' && !last?.terminal ? '（实时）' : ''} · retry x${retries}`;
    cell.setAttribute('aria-label', cell.title);
    cell.onclick = () => selectTile(tile.id);
    heatmap.append(cell);
  });
  const legend = $('#heatmap-legend');
  legend.replaceChildren();
  legend.className = 'heatmap-keys';
  if (workerMode) pids.forEach(pid => {
    const key = node('span', undefined, 'heatmap-key');
    const swatch = node('span', undefined, 'heatmap-swatch');
    swatch.style.background = workerColor(pid, pids);
    key.append(swatch, node('span', `PID ${pid}`)); legend.append(key);
  });
  else if (durations.length) {
    const gradient = node('span', '', 'duration-gradient');
    gradient.style.background = `linear-gradient(to right,hsl(213 75% ${94-durationScale(min,durations)*63}%),hsl(213 75% ${94-durationScale(max,durations)*63}%))`;
    legend.append(node('span', `${min} ms`), gradient, node('span', `${max} ms`));
    if (max - min < Math.max(10, max * .05)) legend.append(node('span', '耗时接近，保留相近颜色'));
  }
  legend.append(node('span', '灰：等待 · 红框：重试'));
}

$('#heatmap-mode').onchange = renderHeatmap;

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
  renderRecovery();
  drawGrid();
}

function renderRecovery() {
  const target = $('#recovery-flow');
  target.replaceChildren();
  const id = $('#tile-select').value;
  const events = (currentJob?.status?.events || []).filter(event => String(event.tile_id) === id).sort((a,b) => a.timestamp_ms-b.timestamp_ms);
  if (!events.length) { target.append(node('span', '点击图像、热力图或时间线上的图块，查看故障恢复过程。', 'muted small')); return; }
  target.append(node('strong', `图块 ${id} · 实际执行事件`));
  const first = events[0].timestamp_ms;
  events.forEach(event => {
    target.append(node('div', `${eventNames[event.event] || event.event} · PID ${event.worker_pid} · 尝试 ${event.attempt_id} · +${event.timestamp_ms - first} ms`, event.event === 'worker_exit' ? 'recovery-exit' : 'recovery-step'));
  });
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
  const source = $('#source-preview');
  if (showSource && currentJob.state === 'complete' && source.complete && source.naturalWidth && source.src.includes(currentJob.ticket)) {
    context.drawImage(source, 0, 0);
    return;
  }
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
    if (tile.retried) {
      context.fillStyle = '#b53249'; context.font = 'bold 10px sans-serif';
      context.fillText(`retry x${Math.max(0, tile.attempt - 1)}`, tile.x + 3, tile.y + tile.height - 5);
    }
    if (String(tile.id) === selected) {
      context.fillStyle = 'rgba(246,181,67,.35)';
      context.fillRect(tile.x, tile.y, tile.width, tile.height);
    }
  });
}

$('#grid').onclick = event => {
  if (showSource) return;
  const canvas = $('#grid');
  const rect = canvas.getBoundingClientRect();
  const x = (event.clientX - rect.left) * canvas.width / rect.width;
  const y = (event.clientY - rect.top) * canvas.height / rect.height;
  const tile = TileView.tiles(currentJob?.status).find(item => x >= item.x && x < item.x + item.width && y >= item.y && y < item.y + item.height);
  if (tile) selectTile(tile.id);
};

function renderTimeline(timeline = $('#timeline'), timelineJobs = currentJob ? [currentJob] : []) {
  timeline.replaceChildren();
  const attempts = timelineJobs.flatMap(job => executionAttempts(job));
  if (!attempts.length) { timeline.append(node('p', '暂无实际派发记录', 'muted small')); return; }
  const start = Math.min(...attempts.map(item => item.start.timestamp_ms));
  const finish = Math.max(...attempts.map(item => item.start.timestamp_ms + item.duration));
  const duration = Math.max(1, finish - start);
  const shared = timeline.id === 'shared-timeline';
  if (!shared) {
    $('#worker-controls').replaceChildren();
    setInfoTip($('#timeline-info'), '每条为实际派发至提交或进程退出的时间段；文字标明作业与图块。点击选择图块。');
  }
  const axis = node('div', undefined, 'time-axis');
  axis.append(node('span', '实际经过时间'));
  const ticks = node('div', undefined, 'time-ticks');
  [0,.25,.5,.75,1].forEach(fraction => ticks.append(node('span', `${Math.round(duration * fraction)} ms`)));
  axis.append(ticks); timeline.append(axis);
  if (shared) timelineJobs.filter(job => job.priority === 'high').forEach(job => {
    const first = attempts.find(item => item.job.ticket === job.ticket);
    if (!first) return;
    const row = node('div', undefined, 'time-row');
    row.append(node('span', '高优先级首次派发', 'small'));
    const track = node('div', undefined, 'track marker-track');
    const marker = node('span', `▼ ${job.owner} · ${(job.job_id || job.ticket).slice(-8)}`, 'dispatch-marker');
    marker.style.left = `${(first.start.timestamp_ms - start) / duration * 100}%`;
    marker.title = `实际首次派发 ${first.start.timestamp_ms} ms（非到达时间）`;
    track.append(marker); row.append(track); timeline.append(row);
  });
  [...new Set(attempts.map(item => item.start.worker_pid))].sort((a,b) => a-b).forEach(pid => {
    const row = node('div', undefined, 'time-row');
    row.append(node('strong', `PID ${pid}`, 'time-worker'));
    const track = node('div', undefined, 'track');
    attempts.filter(item => item.start.worker_pid === pid).forEach(({job, start: dispatched, end, terminal, duration: elapsed}) => {
      const selected = currentTicket === job.ticket && String(dispatched.tile_id) === $('#tile-select').value;
      const bar = node('button', `${job.owner} / ${(job.job_id || job.ticket).slice(-8)} / #${dispatched.tile_id}`, `bar${terminal ? ' interrupted' : !end ? ' running' : end.event === 'worker_exit' ? ' interrupted' : dispatched.attempt_id > 1 ? ' retry' : ''}${selected ? ' selected' : ''}`);
      bar.type = 'button';
      const left = (dispatched.timestamp_ms - start) / duration * 100;
      bar.style.left = `${left}%`; bar.style.width = `${Math.min(elapsed / duration * 100, 100-left)}%`;
      bar.title = `${job.owner} · ${job.job_id || job.ticket} · ${job.priority === 'high' ? '高优先级' : '普通优先级'}\nPID ${pid} · 图块 ${dispatched.tile_id} · 尝试 ${dispatched.attempt_id}\n${terminal ? `${stateNames[job.state]}；结束时间未记录` : `${end ? eventNames[end.event] : '处理中'} · ${elapsed} ms`}`;
      bar.setAttribute('aria-label', bar.title);
      bar.onclick = () => {
        if (currentTicket !== job.ticket) { currentTicket = job.ticket; currentJob = null; renderJob(job); }
        selectTile(dispatched.tile_id);
      };
      track.append(bar);
    });
    row.append(track); timeline.append(row);
  });
}

$('#demo-speed').onchange = async event => {
  const select = event.target;
  select.disabled = true;
  try {
    const settings = await api('/api/demo/settings', {method:'POST', body: JSON.stringify({delay_ms:Number(select.value)})});
    select.value = String(settings.delay_ms);
    message(`演示速度已更新：每块附加 ${settings.delay_ms} ms`);
  } catch (error) { message(error.message); }
  finally { select.disabled = false; }
};
['priority', 'recovery'].forEach(kind => {
  $(`#${kind}-scenario`).onclick = async () => {
    const button = $(`#${kind}-scenario`);
    button.disabled = true;
    try {
      const result = await api('/api/demo/scenario', {method:'POST', body:JSON.stringify({kind})});
      if ([0,1000,2000].includes(result.delay_ms)) $('#demo-speed').value = String(result.delay_ms);
      const first = result.tickets?.[0];
      if (first) { currentTicket = typeof first === 'string' ? first : first.ticket; currentJob = null; }
      $('#scenario-message').textContent = `${kind === 'priority' ? '优先级' : '恢复'}场景已提交；上方队列与下方共用时间轴显示实际执行。`;
      await refresh();
    } catch (error) { message(error.message); }
    finally { button.disabled = false; }
  };
});

$('#compare-image').onclick = () => {
  showSource = !showSource;
  $('#compare-image').textContent = showSource ? '查看处理结果' : '查看原图';
  drawGrid();
};

$('#login-form').onsubmit = async event => {
  event.preventDefault();
  try {
    const path = demoSlot === null ? '/api/login' :
      `/api/demo/client-login?slot=${encodeURIComponent(demoSlot)}&run=${encodeURIComponent(demoRun || '')}`;
    const client = await api(path, {method:'POST', body:JSON.stringify(Object.fromEntries(new FormData(event.target)))});
    if (demoSlot !== null) demoToken = client.token;
    showUser(client);
  }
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
$('#tile-select').onchange = () => selectTile($('#tile-select').value);
const infoTooltip = node('div', undefined, 'info-tooltip');
infoTooltip.id = 'info-tooltip';
infoTooltip.hidden = true;
document.body.append(infoTooltip);
let activeInfoTip = null;

function placeInfoTooltip(tip) {
  const rect = tip.getBoundingClientRect();
  const width = infoTooltip.offsetWidth;
  const height = infoTooltip.offsetHeight;
  infoTooltip.style.left = `${Math.max(8, Math.min(rect.left, window.innerWidth - width - 8))}px`;
  const top = rect.bottom + height + 8 < window.innerHeight ? rect.bottom + 6 : rect.top - height - 6;
  infoTooltip.style.top = `${Math.max(8, top)}px`;
}

function setInfoTip(tip, content) {
  tip.dataset.tip = content;
  tip.setAttribute('aria-label', content);
  if (activeInfoTip === tip) {
    infoTooltip.textContent = content;
    placeInfoTooltip(tip);
  }
}

function showInfoTooltip(tip) {
  if (!tip?.dataset.tip) return;
  activeInfoTip = tip;
  infoTooltip.textContent = tip.dataset.tip;
  infoTooltip.hidden = false;
  placeInfoTooltip(tip);
}

function hideInfoTooltip(tip) {
  if (activeInfoTip !== tip) return;
  activeInfoTip = null;
  infoTooltip.hidden = true;
}

document.querySelectorAll('.info-tip').forEach(tip => {
  setInfoTip(tip, tip.getAttribute('title'));
  tip.removeAttribute('title');
  tip.addEventListener('pointerenter', () => showInfoTooltip(tip));
  tip.addEventListener('pointerleave', () => hideInfoTooltip(tip));
  tip.addEventListener('focus', () => showInfoTooltip(tip));
  tip.addEventListener('blur', () => hideInfoTooltip(tip));
});
window.addEventListener('scroll', () => { if (activeInfoTip) hideInfoTooltip(activeInfoTip); }, true);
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
  $('#login-form').elements.namedItem('username').value = username;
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
      if (!(await api('/api/jobs')).jobs.some(job => job.ticket === `demo-${slot}`)) {
        const sourceResponse = await fetch('/api/demo/source', {headers: {'X-Demo-Token': demoToken}});
        if (!sourceResponse.ok) throw Error('客户端图片加载失败');
        await api('/api/demo/submit', {method: 'POST', body: await sourceResponse.arrayBuffer()});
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
