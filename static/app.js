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
let detailTileId = null;
let detailPreviousFocus = null;
let selectedWorkerPid = null;
let heatmapClickTimer;
let selectedTimelinePid = '';
let timelineMoreOpen = false;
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
  closeTileDetail();
  currentTicket = null;
  currentJob = null;
  selectedWorkerPid = null;
  selectedTimelinePid = '';
  timelineMoreOpen = false;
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
  $('#timeline-pid').replaceChildren(node('option', '参与进程总览'));
  $('#worker-controls').replaceChildren();
  $('#server-jobs-panel').hidden = true;
  $('#queues-panel').hidden = true;
  $('#inodes-panel').hidden = true;
  inodeSnapshot = '';
  inodeData = null;
  selectedInodeId = 0;
  currentUser = user;
  document.querySelectorAll('.drawer-content').forEach(content => { content.hidden = true; });
  document.querySelectorAll('.drawer-nav button').forEach(button => { button.classList.remove('active'); button.setAttribute('aria-current', 'false'); });
  $('#close-tools').hidden = true;
  document.querySelectorAll('[data-admin-tool]').forEach(button => { button.hidden = user?.role !== 'admin'; });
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
  }
}

async function refresh() {
  if (!currentUser) return;
  const user = currentUser;
  const result = await api('/api/jobs');
  if (currentUser !== user) return;
  jobs = result.jobs.reverse();
  renderJobList();
  if (currentTicket) {
    const job = jobs.find(item => item.ticket === currentTicket);
    if (job) renderJob(job);
  } else if (jobs.length) selectJob(jobs[0].ticket);
  $('#server-jobs-panel').hidden = currentUser.role !== 'admin';
  $('#queues-panel').hidden = currentUser.role !== 'admin';
  if (currentUser.role === 'admin') {
    $('#inodes-panel').hidden = false;
    try {
      const inodes = await api('/api/inodes');
      if (currentUser === user) renderInodes(inodes);
    } catch (error) {
      if (currentUser === user) $('#inode-summary').textContent = `inode 状态读取失败：${error.message}`;
    }
    try {
      const extension = await api('/api/extensions');
      if (currentUser !== user) return;
      renderCache(extension.cache);
      const policy = {priority: '严格优先级', fifo: '先入先出', round_robin: '作业轮转', aging: '老化调度'}[extension.policy] || extension.policy;
      setInfoTip($('#queue-info'), `按服务端队列顺序显示等待中的图块和忙碌进程。当前策略：${policy}${extension.policy === 'aging' ? `，等待中的图块每 ${extension.aging_ms} 毫秒提升一级，同级按入队顺序派发` : ''}。演示按钮会创建真实作业，并把图块延时设为至少 1 秒；故障恢复演示启动后可终止忙碌 PID。下方汇总当前作业列表中各 PID 的图块记录。`);
    } catch (error) {
      if (currentUser === user) $('#cache-capacity').textContent = `缓存状态读取失败：${error.message}`;
    }
    try {
      const settings = await api('/api/demo/settings');
      if (currentUser !== user) return;
      const speed = $('#demo-speed');
      if (document.activeElement !== speed) {
        const value = String(settings.delay_ms);
        if (![...speed.options].some(option => option.value === value)) {
          const option = node('option', `${value} 毫秒`);
          option.value = value;
          speed.append(option);
        }
        speed.value = value;
      }
    } catch (error) {
      if (currentUser === user) message(error.message);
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
      entries.slice(0, 50).forEach(tile => list.append(node('li', `${tile.job_id} / 图块 ${tile.tile_id}`)));
      if (!entries.length) list.append(node('li', queues.persistent_service === false ? 'TCP 模式可查看实时队列' : '队列为空', 'muted'));
      if (entries.length > 50) list.append(node('li', `另有 ${entries.length - 50} 块`, 'muted'));
    });
    const workers = $('#global-workers');
    workers.replaceChildren();
    const liveWorkers = queues.workers || [];
    const busyWorkers = liveWorkers.filter(worker => worker.job_id);
    workers.hidden = !busyWorkers.length;
    busyWorkers.forEach(worker => {
      const row = node('div', undefined, 'worker-row');
      row.append(node('span', `PID ${worker.pid} · ${worker.job_id} / 图块 ${worker.tile_id} / 尝试 ${worker.attempt_id}`));
      row.append(killButton(worker.pid));
      workers.append(row);
    });
    renderWorkerOverview(queues);
  }
}

function renderJobList() {
  const list = $('#jobs');
  list.replaceChildren();
  const query = $('#job-search').value.trim().toLowerCase();
  const visible = jobs.filter(job => !query || [job.job_id, job.ticket, job.owner, operationNames[job.operation]]
    .some(value => String(value || '').toLowerCase().includes(query)));
  $('#job-count').textContent = `${visible.length} / ${jobs.length}`;
  if (!visible.length) { list.append(node('p', jobs.length ? '没有匹配的作业' : '暂无作业', 'muted small')); return; }
  visible.forEach(job => {
    const row = node('div', undefined, 'job-row');
    const button = node('button', undefined, `job${job.ticket === currentTicket ? ' active' : ''}`);
    button.type = 'button';
    button.append(node('strong', `${operationNames[job.operation]}${job.fault_requested ? ' · 故障演示' : ''}`));
    button.append(node('span', stateNames[job.state] || job.state, `state ${job.state}`));
    button.append(node('small', `${job.owner} · ${job.priority === 'high' ? '高优先级' : '普通优先级'}`));
    button.append(node('small', job.job_id || job.ticket.slice(0, 8)));
    button.onclick = () => selectJob(job.ticket);
    row.append(button);
    if (!job.ticket.startsWith('demo-') && ['complete', 'failed', 'cancelled', 'unavailable'].includes(job.state)) {
      const remove = node('button', '删除', 'job-delete');
      remove.type = 'button';
      remove.setAttribute('aria-label', `删除作业 ${job.job_id || job.ticket}`);
      remove.onclick = async () => {
        if (!window.confirm(`删除作业 ${job.job_id || job.ticket} 及其保存的图像和图块？`)) return;
        remove.disabled = true;
        try {
          await api(`/api/jobs/${job.ticket}`, {method: 'DELETE'});
          if (currentTicket === job.ticket) showUser(currentUser);
          else await refresh();
          message('作业已删除');
        } catch (error) { message(error.message); remove.disabled = false; }
      };
      row.append(remove);
    }
    list.append(row);
  });
}

$('#job-search').oninput = renderJobList;

function renderWorkerOverview(queues) {
  const target = $('#worker-overview');
  target.replaceChildren();
  const stats = new Map();
  const seen = new Set();
  jobs.forEach(job => {
    if (!job.job_id || seen.has(job.job_id) || !job.status?.events?.length) return;
    seen.add(job.job_id);
    const starts = new Map();
    (job.status?.events || []).forEach(event => {
      const key = `${event.worker_pid}/${event.tile_id}/${event.attempt_id}`;
      if (event.event === 'tile_dispatched') { starts.set(key, event.timestamp_ms); return; }
      if (!['tile_committed', 'worker_exit'].includes(event.event)) return;
      const pid = event.worker_pid;
      if (!stats.has(pid)) stats.set(pid, {pid, tiles: 0, exits: 0, duration: 0, jobs: new Set(), ticket: job.ticket});
      const entry = stats.get(pid);
      entry.jobs.add(job.job_id);
      if (event.event === 'tile_committed') entry.tiles++;
      else entry.exits++;
      if (starts.has(key)) entry.duration += Math.max(0, event.timestamp_ms - starts.get(key));
    });
  });
  const live = queues.workers || [];
  const slots = queues.slots || live;
  const busy = live.filter(worker => worker.job_id).length;
  target.append(node('p', `进程池总数：${slots.length} · 忙碌进程：${busy} · 有图块事件的作业：${seen.size} · 历史参与处理的 PID：${stats.size}`, 'small muted'));
  const entries = [...stats.values()].sort((a, b) => b.tiles - a.tiles || b.duration - a.duration);
  if (!entries.length) { target.append(node('p', '暂无图块处理记录', 'small muted')); return; }
  const table = node('table');
  const head = node('thead');
  const header = node('tr');
  ['PID', '完成图块', '参与作业', '处理时长', '进程中断'].forEach(label => header.append(node('th', label)));
  head.append(header);
  table.append(head);
  const body = node('tbody');
  entries.forEach(entry => {
    const row = node('tr');
    const cell = node('td');
    const button = node('button', String(entry.pid), 'text-button');
    button.onclick = () => { selectJob(entry.ticket); selectedWorkerPid = entry.pid; selectedTimelinePid = String(entry.pid); };
    cell.append(button);
    row.append(cell);
    [entry.tiles, entry.jobs.size, `${entry.duration} 毫秒`, entry.exits].forEach(value => row.append(node('td', value)));
    body.append(row);
  });
  table.append(body);
  const scroll = node('div', undefined, 'table-scroll');
  scroll.append(table);
  target.append(scroll);
}

function renderCache(cache) {
  if (!cache) return;
  const capacity = Number(cache.capacity) || 0;
  const entries = Number(cache.entries) || 0;
  const hits = Number(cache.hits) || 0;
  const misses = Number(cache.misses) || 0;
  const hitRate = hits + misses ? hits / (hits + misses) * 100 : 0;
  $('#cache-capacity').textContent = capacity ? `容量：${capacity} 块（${(capacity / 256).toFixed(1)} MiB）` : '缓存已关闭';
  $('#cache-occupancy').textContent = `${entries} / ${capacity} 块`;
  $('#cache-occupancy-bar').value = capacity ? entries / capacity * 100 : 0;
  $('#cache-hit-rate').textContent = hits + misses ? `${hitRate.toFixed(1)}%` : '暂无读取';
  $('#cache-hit-bar').value = hitRate;
  const counters = $('#cache-counters');
  counters.replaceChildren();
  [['命中', hits], ['未命中', misses], ['磁盘读取', cache.disk_reads], ['淘汰', cache.evictions], ['写入失效', cache.invalidations]]
    .forEach(([label, value]) => {
      const item = node('div');
      item.append(node('strong', label), node('span', Number(value || 0).toLocaleString('zh-CN')));
      counters.append(item);
    });
}

$('#demo-speed').onchange = async event => {
  const select = event.target;
  select.disabled = true;
  try {
    const settings = await api('/api/demo/settings', {method: 'POST', body: JSON.stringify({delay_ms: Number(select.value)})});
    select.value = String(settings.delay_ms);
    message(`图块延时已设为 ${settings.delay_ms} 毫秒`);
  } catch (error) { message(error.message); }
  finally { select.disabled = false; }
};

['priority', 'recovery'].forEach(kind => {
  $(`#${kind}-scenario`).onclick = async () => {
    const buttons = [$('#priority-scenario'), $('#recovery-scenario')];
    buttons.forEach(button => { button.disabled = true; });
    try {
      const result = await api('/api/demo/scenario', {method: 'POST', body: JSON.stringify({kind})});
      $('#demo-speed').value = String(result.delay_ms);
      selectJob(result.tickets[0]);
      message(kind === 'priority' ? '已启动普通与高优先级作业' : '已启动故障恢复作业，可终止忙碌 PID');
    } catch (error) { message(error.message); }
    finally { buttons.forEach(button => { button.disabled = false; }); }
  };
});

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
  closeTileDetail();
  makeImageQueue();
  tileImages.clear();
  selectedWorkerPid = null;
  selectedTimelinePid = '';
  timelineMoreOpen = false;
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
  if (detailTileId !== null) renderTileDetail();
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

function renderHeatmap() {
  const heatmap = $('#heatmap');
  heatmap.replaceChildren();
  const status = currentJob?.status;
  if (!status) return;
  const workerMode = $('#heatmap-mode').value === 'worker';
  const tiles = TileView.tiles(status);
  const events = status.events || [];
  const dispatched = events.filter(event => event.event === 'tile_dispatched');
  const pids = [...new Set(dispatched.map(event => event.worker_pid))];
  const picker = $('#heatmap-worker');
  picker.hidden = !workerMode;
  if (workerMode) {
    if (!pids.includes(selectedWorkerPid)) selectedWorkerPid = pids[0] ?? null;
    picker.replaceChildren();
    pids.forEach(pid => { const option = node('option', `PID ${pid}`); option.value = pid; picker.append(option); });
    if (selectedWorkerPid !== null) picker.value = String(selectedWorkerPid);
    picker.disabled = !pids.length;
  }
  const now = Date.now();
  const durations = dispatched.map(start => {
    const end = events.find(event => event.tile_id === start.tile_id && event.attempt_id === start.attempt_id &&
      event.worker_pid === start.worker_pid && ['tile_committed','worker_exit'].includes(event.event));
    return Math.max(1, (end?.timestamp_ms || now) - start.timestamp_ms);
  });
  const maxDuration = Math.max(1, ...durations);
  let selectedCount = 0;
  setInfoTip($('#heatmap-info'), workerMode
    ? `共 ${tiles.length} 块。青绿色高亮选中 PID 的图块，灰色表示其他进程或等待。悬停查看真实 PID 与耗时；双击打开单块详情。`
    : `共 ${tiles.length} 块。每格是一块图像；灰色表示等待，黄色越深表示耗时越长。悬停查看细节，双击打开单块详情。`);
  heatmap.style.gridTemplateColumns = `repeat(${Math.ceil(status.width / 64)}, minmax(0, 1fr))`;
  tiles.forEach(tile => {
    const attempts = dispatched.filter(event => event.tile_id === tile.id);
    const last = attempts[attempts.length - 1];
    const cell = node('div', undefined, 'heatmap-cell');
    cell.ondblclick = () => { clearTimeout(heatmapClickTimer); openTileDetail(tile.id); };
    if (last) {
      const index = dispatched.indexOf(last);
      const duration = durations[index];
      if (tile.state !== 'waiting') {
        cell.style.background = workerMode
          ? last.worker_pid === selectedWorkerPid ? `hsl(171 72% ${82 - Math.round(30 * duration / maxDuration)}%)` : '#cbd8de'
          : `hsl(43 95% ${90 - Math.round(38 * duration / maxDuration)}%)`;
        if (workerMode && last.worker_pid === selectedWorkerPid) selectedCount++;
      }
      cell.title = `图块 ${tile.id} (${tile.x}, ${tile.y})，${tile.width}×${tile.height}\n状态：${tile.state}\n最后执行 PID：${last.worker_pid}\n当前尝试耗时：${duration} ms${tile.state === 'running' ? '（处理中）' : ''}\n尝试次数：${attempts.length}${tile.retried ? '\n发生过重试' : ''}`;
      if (workerMode) cell.onclick = () => {
        clearTimeout(heatmapClickTimer);
        heatmapClickTimer = setTimeout(() => {
          selectedWorkerPid = last.worker_pid;
          selectedTimelinePid = String(last.worker_pid);
          renderHeatmap();
          renderTimeline();
        }, 500);
      };
    } else cell.title = `图块 ${tile.id} (${tile.x}, ${tile.y})，${tile.width}×${tile.height}\n等待分配`;
    heatmap.append(cell);
  });
  const legend = $('#heatmap-legend');
  legend.replaceChildren();
  if (!workerMode) {
    legend.className = '';
  } else {
    legend.className = 'heatmap-keys';
    const key = node('span', undefined, 'heatmap-key');
    const swatch = node('span', undefined, 'heatmap-swatch');
    swatch.style.background = '#20a99a';
    key.append(swatch, node('span', selectedWorkerPid === null ? '暂无参与进程' : `PID ${selectedWorkerPid} · ${selectedCount} 块`));
    legend.append(key);
    if (selectedWorkerPid !== null) legend.append(node('span', '灰色：其他进程或等待', 'small muted'));
  }
}

$('#heatmap-mode').onchange = renderHeatmap;
$('#heatmap-worker').onchange = event => { selectedWorkerPid = Number(event.target.value); selectedTimelinePid = event.target.value; renderHeatmap(); renderTimeline(); };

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
    if (String(tile.id) === selected) {
      context.fillStyle = 'rgba(246,181,67,.35)';
      context.fillRect(tile.x, tile.y, tile.width, tile.height);
    }
  });
}

let gridClickTimer;
$('#grid').onclick = event => {
  if (showSource) return;
  const canvas = $('#grid');
  const rect = canvas.getBoundingClientRect();
  const x = (event.clientX - rect.left) * canvas.width / rect.width;
  const y = (event.clientY - rect.top) * canvas.height / rect.height;
  const tile = TileView.tiles(currentJob?.status).find(item => x >= item.x && x < item.x + item.width && y >= item.y && y < item.y + item.height);
  if (tile) {
    clearTimeout(gridClickTimer);
    gridClickTimer = setTimeout(() => {
      $('#tile-select').value = tile.id;
      renderHistory();
      openToolDrawer('records');
    }, 500);
  }
};

function openTileDetail(tileId) {
  if (!currentJob?.status || !TileView.tiles(currentJob.status).some(tile => tile.id === tileId)) return;
  detailTileId = tileId;
  detailPreviousFocus = document.activeElement;
  if (activeInfoTip) hideInfoTooltip(activeInfoTip);
  $('#tile-detail-overlay').hidden = false;
  document.body.classList.add('tile-detail-open');
  $('.tile-detail-content').scrollTop = 0;
  renderTileDetail();
  $('#tile-detail-close').focus();
}

function closeTileDetail() {
  if (detailTileId === null) return;
  detailTileId = null;
  $('#tile-detail-overlay').hidden = true;
  document.body.classList.remove('tile-detail-open');
  if (detailPreviousFocus?.isConnected) detailPreviousFocus.focus();
  detailPreviousFocus = null;
}

$('#tile-detail-close').onclick = closeTileDetail;
$('#tile-detail-overlay').onclick = event => {
  if (event.target === $('#tile-detail-overlay')) closeTileDetail();
};
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && detailTileId !== null) closeTileDetail();
});

function renderTileDetail() {
  const job = currentJob;
  const status = job?.status;
  const tile = TileView.tiles(status).find(item => item.id === detailTileId);
  if (!tile) { closeTileDetail(); return; }
  const events = (status.events || []).filter(item => item.tile_id === tile.id)
    .sort((a, b) => a.timestamp_ms - b.timestamp_ms);
  const dispatches = events.filter(item => item.event === 'tile_dispatched');
  const attempts = dispatches.map(start => ({start, end: events.find(item =>
    item.attempt_id === start.attempt_id && item.worker_pid === start.worker_pid &&
    ['tile_committed', 'worker_exit'].includes(item.event))}));
  const last = events[events.length - 1];
  const state = tile.state === 'complete' ? 'complete' : job.state === 'failed' ? 'failed' : tile.state;
  const labels = {waiting:'等待派发', running:'处理中', complete:'已完成', failed:'处理失败'};
  const formatClock = timestamp => new Date(timestamp).toLocaleTimeString('zh-CN', {hour12:false}) + '.' + String(timestamp % 1000).padStart(3, '0');
  const formatDuration = duration => duration >= 1000 ? `${(duration / 1000).toFixed(2)} 秒` : `${Math.max(0, Math.round(duration))} 毫秒`;
  $('#tile-detail-title').textContent = `图块 ${tile.id} · 单块执行详情`;
  $('#tile-detail-subtitle').textContent = `${job.owner} · 作业 ${job.job_id || job.ticket} · ${job.priority === 'high' ? '高优先级' : '普通优先级'}`;
  $('#tile-detail-state').textContent = labels[state] || state;
  $('#tile-detail-state').className = `tile-detail-state ${state}`;
  const metrics = $('#tile-detail-metrics');
  metrics.replaceChildren();
  [
    ['图块位置', `(${tile.x}, ${tile.y})`],
    ['图块尺寸', `${tile.width} × ${tile.height}`],
    ['派发次数', String(dispatches.length)],
    ['参与 PID', [...new Set(dispatches.map(item => item.worker_pid))].join('、') || '—'],
    ['进程退出次数', String(events.filter(item => item.event === 'worker_exit').length)],
    ['最后结果', last?.event === 'tile_committed' ? '提交成功' : labels[state] || state]
  ].forEach(([label, value]) => {
    const metric = node('div');
    metric.append(node('span', label), node('strong', value));
    metrics.append(metric);
  });
  const firstTime = events[0]?.timestamp_ms ?? Date.now();
  const lastTime = state === 'running' ? Date.now() : last?.timestamp_ms ?? firstTime;
  const span = Math.max(1, lastTime - firstTime);
  const axis = $('#tile-detail-axis');
  axis.replaceChildren(node('span', events.length ? `起点 ${formatClock(firstTime)}` : '等待首次派发'));
  if (events.length) axis.append(node('span', `时间跨度 ${formatDuration(span)}`));
  const container = $('#tile-detail-attempts');
  container.replaceChildren();
  if (!attempts.length) container.append(node('p', '等待工作进程派发。', 'muted small'));
  attempts.forEach(({start, end}) => {
    const stopped = end?.event === 'worker_exit';
    const finish = end?.timestamp_ms ?? (state === 'running' ? Date.now() : lastTime);
    const outcome = !end ? '处理中' : stopped ? '进程退出' : '提交成功';
    const row = node('div', undefined, 'tile-detail-attempt');
    const heading = node('div', undefined, 'tile-detail-attempt-head');
    heading.append(node('strong', `第 ${start.attempt_id} 次 · PID ${start.worker_pid}`),
      node('span', `${outcome} · ${formatDuration(finish - start.timestamp_ms)}`));
    const track = node('div', undefined, 'tile-detail-track');
    const bar = node('div', undefined, `tile-detail-bar ${!end ? 'running' : stopped ? 'interrupted' : start.attempt_id > 1 ? 'retry' : 'complete'}`);
    const left = (start.timestamp_ms - firstTime) / span * 100;
    bar.style.left = `${left}%`;
    bar.style.width = `${Math.min(100 - left, Math.max(.8, (finish - start.timestamp_ms) / span * 100))}%`;
    bar.title = `${formatClock(start.timestamp_ms)} → ${end ? formatClock(end.timestamp_ms) : '处理中'}`;
    track.append(bar);
    const times = node('div', undefined, 'tile-detail-times');
    times.append(node('span', `派发 ${formatClock(start.timestamp_ms)}`),
      node('span', end ? `结束 ${formatClock(end.timestamp_ms)}` : '等待结束'));
    row.append(heading, track, times);
    container.append(row);
  });
  const body = $('#tile-detail-events');
  body.replaceChildren();
  events.forEach((item, index) => {
    const row = node('tr');
    [formatClock(item.timestamp_ms), item.attempt_id, item.worker_pid,
      eventNames[item.event] || item.event,
      index ? formatDuration(item.timestamp_ms - events[index - 1].timestamp_ms) : '—']
      .forEach(value => row.append(node('td', value)));
    if (item.event === 'worker_exit') row.className = 'tile-detail-failure';
    body.append(row);
  });
  if (!events.length) {
    const row = node('tr');
    const cell = node('td', '等待首次派发。');
    cell.colSpan = 5;
    row.append(cell);
    body.append(row);
  }
}

$('#grid').ondblclick = event => {
  clearTimeout(gridClickTimer);
  if (showSource || !currentJob?.status) return;
  const canvas = $('#grid');
  const rect = canvas.getBoundingClientRect();
  const x = (event.clientX - rect.left) * canvas.width / rect.width;
  const y = (event.clientY - rect.top) * canvas.height / rect.height;
  const tile = TileView.tiles(currentJob.status).find(item => x >= item.x && x < item.x + item.width && y >= item.y && y < item.y + item.height);
  if (tile) openTileDetail(tile.id);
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
    const busyPids = [...new Set(busy.map(event => event.worker_pid))];
    const shown = selectedTimelinePid ? busyPids.filter(pid => String(pid) === selectedTimelinePid) : busyPids.slice(0, 8);
    shown.forEach(pid => controls.append(killButton(pid)));
    if (!selectedTimelinePid && busyPids.length > 8) {
      const more = node('details', undefined, 'worker-kill-more');
      more.append(node('summary', `其余 ${busyPids.length - 8} 个忙碌进程的中断按钮`));
      busyPids.slice(8).forEach(pid => more.append(killButton(pid)));
      controls.append(more);
    }
  }
  const tip = $('#timeline-info');
  const guidance = '每段对应一次图块处理。青绿：已完成；黄色：处理中；红色：进程中断；深黄：重试完成。悬停查看耗时，点击查看图块记录。';
  setInfoTip(tip, guidance);
  const starts = events.filter(event => event.event === 'tile_dispatched');
  if (!starts.length) {
    $('#timeline-pid').replaceChildren(node('option', '参与进程总览'));
    timeline.append(node('p', '暂无记录', 'muted small'));
    return;
  }
  const start = Math.min(...starts.map(event => event.timestamp_ms));
  const lastEvent = Math.max(...events.map(event => event.timestamp_ms));
  const running = starts.some(dispatched => !events.some(end => end.worker_pid === dispatched.worker_pid &&
    end.tile_id === dispatched.tile_id && end.attempt_id === dispatched.attempt_id &&
    ['tile_committed', 'worker_exit'].includes(end.event)));
  const finish = running ? Math.max(lastEvent, Date.now()) : lastEvent;
  const duration = Math.max(1, finish - start);
  const formatTime = ms => ms >= 1000 ? `${(ms / 1000).toFixed(1)} 秒` : `${Math.round(ms)} 毫秒`;
  const committed = events.filter(event => event.event === 'tile_committed').length;
  const interrupted = events.filter(event => event.event === 'worker_exit').length;
  setInfoTip(tip, `${guidance}\n${new Set(starts.map(event => event.worker_pid)).size} 个 PID 参与；已完成 ${committed} 块；派发 ${starts.length} 次；中断 ${interrupted} 次；时间跨度 ${formatTime(duration)}。参与进程总览默认显示派发图块最多的 8 个 PID，可展开其余进程。`);
  const axis = node('div', undefined, 'time-axis');
  axis.append(node('span', '时间'));
  const ticks = node('div', undefined, 'time-ticks');
  [0, .25, .5, .75, 1].forEach(fraction => ticks.append(node('span', formatTime(duration * fraction))));
  axis.append(ticks);
  timeline.append(axis);
  const pids = [...new Set(starts.map(event => event.worker_pid))];
  pids.sort((a, b) => starts.filter(event => event.worker_pid === b).length - starts.filter(event => event.worker_pid === a).length || a - b);
  const picker = $('#timeline-pid');
  picker.replaceChildren();
  const allOption = node('option', '参与进程总览');
  allOption.value = '';
  picker.append(allOption);
  pids.forEach(pid => { const option = node('option', `PID ${pid}`); option.value = pid; picker.append(option); });
  if (!pids.map(String).includes(selectedTimelinePid)) selectedTimelinePid = '';
  picker.value = selectedTimelinePid;
  const visible = selectedTimelinePid ? pids.filter(pid => String(pid) === selectedTimelinePid) : pids.slice(0, 8);
  const extra = !selectedTimelinePid && pids.length > 8 ? node('details', undefined, 'time-more') : null;
  if (extra) {
    extra.append(node('summary', `其余 ${pids.length - 8} 个参与进程`));
    extra.open = timelineMoreOpen;
    extra.ontoggle = () => { timelineMoreOpen = extra.open; };
  }
  const appendRow = (pid, destination) => {
    const row = node('div', undefined, 'time-row');
    const pidStarts = starts.filter(event => event.worker_pid === pid);
    const details = pidStarts.map(dispatched => ({dispatched, end: events.find(event =>
      event.worker_pid === pid && event.tile_id === dispatched.tile_id &&
      event.attempt_id === dispatched.attempt_id && ['tile_committed', 'worker_exit'].includes(event.event))}));
    const label = node('div', undefined, 'time-worker');
    label.append(node('strong', `PID ${pid}`, 'pid'));
    row.append(label);
    const track = node('div', undefined, 'track');
    details.forEach(({dispatched, end}) => {
      const elapsed = Math.max(0, (end?.timestamp_ms || finish) - dispatched.timestamp_ms);
      const outcome = !end ? '处理中' : end.event === 'worker_exit' ? '进程中断' : '已完成';
      const bar = node('button', undefined, `bar${!end ? ' running' : end.event === 'worker_exit' ? ' interrupted' : dispatched.attempt_id > 1 ? ' retry' : ''}`);
      bar.type = 'button';
      const left = (dispatched.timestamp_ms - start) / duration * 100;
      const width = Math.max(0, (end?.timestamp_ms || finish) - dispatched.timestamp_ms) / duration * 100;
      bar.style.left = `${left}%`;
      bar.style.width = `${Math.min(width, 100 - left)}%`;
      bar.textContent = String(dispatched.tile_id);
      bar.title = [`PID ${pid} · 图块 ${dispatched.tile_id} · 第 ${dispatched.attempt_id} 次尝试`, `${outcome} · ${formatTime(elapsed)}`, '点击查看图块记录'].join(String.fromCharCode(10));
      bar.setAttribute('aria-label', bar.title.replace(/\n/g, '，'));
      bar.onclick = () => { $('#tile-select').value = dispatched.tile_id; renderHistory(); };
      track.append(bar);
    });
    row.append(track);
    destination.append(row);
  };
  visible.forEach(pid => appendRow(pid, timeline));
  if (extra) {
    pids.slice(8).forEach(pid => appendRow(pid, extra));
    timeline.append(extra);
  }
}

$('#timeline-pid').onchange = event => { selectedTimelinePid = event.target.value; if (selectedTimelinePid) selectedWorkerPid = Number(selectedTimelinePid); renderTimeline(); renderHeatmap(); };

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
$('#tile-select').onchange = renderHistory;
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
$('#drawer-monitor').append($('#server-jobs-panel'), $('#queues-panel'));
$('#drawer-storage').append($('#inodes-panel'));
$('#drawer-records').append($('#timeline-panel'), $('#history-panel'));
$('#drawer-demo').append($('#demo-panel'));
$('#main-panel').append($('#tool-drawer'));
function openToolDrawer(section = currentUser?.role === 'admin' ? 'monitor' : 'records') {
  if (currentUser?.role !== 'admin' && section !== 'records') section = 'records';
  document.querySelectorAll('.drawer-nav button').forEach(button => {
    button.classList.toggle('active', button.dataset.tool === section);
    button.setAttribute('aria-current', button.dataset.tool === section ? 'page' : 'false');
  });
  document.querySelectorAll('.drawer-content').forEach(content => { content.hidden = content.id !== `drawer-${section}`; });
  $('#close-tools').hidden = false;
  $('#tool-drawer').scrollIntoView({behavior: 'smooth', block: 'start'});
}
$('#close-tools').onclick = () => {
  document.querySelectorAll('.drawer-content').forEach(content => { content.hidden = true; });
  document.querySelectorAll('.drawer-nav button').forEach(button => { button.classList.remove('active'); button.setAttribute('aria-current', 'false'); });
  $('#close-tools').hidden = true;
};
document.querySelectorAll('.drawer-nav button').forEach(button => {
  button.onclick = () => openToolDrawer(button.dataset.tool);
});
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
