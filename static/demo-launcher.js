// One administrator click opens four independent client views and submits four images.
(() => {
  const button = document.getElementById('demo-start');
  const resetButton = document.getElementById('demo-reset');
  const message = document.getElementById('demo-message');
  const links = document.getElementById('demo-links');
  let starting = false;
  let revision = 0;
  let windows = [];
  const defaultNames = ['normal.ppm', 'normal-2.ppm', 'normal-3.ppm', 'normal-4.ppm'];
  const inputs = [...document.querySelectorAll('.demo-source')];
  inputs.forEach((input, index) => input.onchange = () => {
    const status = input.parentElement.querySelector('.sample-source');
    status.textContent = input.files[0]
      ? input.files[0].name
      : defaultNames[index];
  });
  function encode(bytes) {
    let value = '';
    for (let i = 0; i < bytes.length; i += 8192) {
      value += String.fromCharCode.apply(null, bytes.subarray(i, i + 8192));
    }
    return btoa(value);
  }
  function showState(state) {
    const labels = {not_submitted:'未提交',submitting:'提交中',queued:'等待计算',running:'计算中',complete:'已完成',failed:'失败',cancelled:'已取消'};
    const clients = (state.jobs || []).map((job,i) => `客户端 ${i+1}：${labels[job.client_state || job.status?.state || 'not_submitted'] || '等待'}`).join('；');
    message.textContent = state.state === 'idle' ? '尚未开始或本轮已重置，可启动四个客户端。' :
      state.state === 'complete' ? ((state.jobs || []).every(job => job.verification?.passed) ? '四张图片处理完成，拼图校验通过；可再次启动。' : '处理已结束，请检查各客户端校验结果。') :
      `${clients}${state.state === 'waiting' ? '。没有正在计算的任务；可打开未提交的客户端，或放弃未提交客户端并重置。' : ''}`;
    button.disabled = ['waiting','running'].includes(state.state);
    resetButton.disabled = !state.run_id || state.can_reset === false;
  }
  async function poll() {
    if (starting || document.getElementById('demo-panel').hidden) return;
    const observed = revision;
    try {
      const response = await fetch('/api/demo');
      const state = await response.json();
      if (observed === revision && !starting && response.ok) showState(state);
    } catch (_) { /* The next poll retries without replacing actionable errors. */ }
  }
  resetButton.onclick = async () => {
    if (starting) return;
    starting = true; ++revision;
    resetButton.disabled = true;
    try {
      const response = await fetch('/api/demo');
      const state = await response.json();
      if (!response.ok) throw Error(state.error || '状态查询失败');
      if (!state.run_id) { showState(state); return; }
      const reset = await fetch('/api/demo/reset', {method:'POST',body:JSON.stringify({run_id:state.run_id})});
      const result = await reset.json();
      if (!reset.ok) throw Error(result.error || '重置失败');
      links.replaceChildren();
      showState(result);
    } catch (error) { message.textContent = error.message; resetButton.disabled = false; }
    finally { starting = false; }
  };
  setInterval(poll, 1500);
  button.onclick = async () => {
    if (starting) return;
    starting = true;
    ++revision;
    button.disabled = true;
    const newlyOpened = [];
    message.textContent = '正在向共用服务提交演示，并打开四个客户端窗口…';
    try {
      const width = Math.floor(screen.availWidth / 2);
      const height = Math.floor(screen.availHeight / 2);
      for (let i = 0; i < 4; i++) {
        if (!windows[i] || windows[i].closed) {
          windows[i] = window.open('about:blank', `os-client-${i}`,
            `popup,width=${width},height=${height},left=${(i%2)*width},top=${Math.floor(i/2)*height}`);
          if (windows[i]) newlyOpened.push(windows[i]);
        }
        if (!windows[i]) continue;
        if (windows[i].location.href === 'about:blank') {
          windows[i].document.body.textContent = `客户端 ${i + 1} 正在等待启动…`;
        }
      }
      const images = await Promise.all(inputs.map(async (input, index) => {
        if (input.files[0]) return encode(new Uint8Array(await input.files[0].arrayBuffer()));
        const response = await fetch(`/api/demo/sample?client=${index}`);
        if (!response.ok) throw Error(`客户端 ${index + 1} 的示例图片加载失败。`);
        return encode(new Uint8Array(await response.arrayBuffer()));
      }));
      const operation = document.getElementById('demo-operation').value;
      const response = await fetch('/api/demo/start', {method:'POST',
        body:JSON.stringify({operation, images})});
      const data = await response.json();
      if (!response.ok) throw Error(data.error || '演示启动失败');
      if (data.jobs?.length !== 4) throw Error('服务未准备好四个客户端');
      if (!data.run_id) throw Error('服务未返回演示编号');
      links.replaceChildren();
      for (let index = 0; index < 4; index++) {
        const url = `/?demo_slot=${index}&demo_run=${encodeURIComponent(data.run_id)}`;
        const client = windows[index];
        if (client && !client.closed) client.location.href = url;
        const link = document.createElement('a');
        link.href = url; link.target = '_blank'; link.rel = 'noopener';
        link.textContent = `打开客户端 ${index + 1}`; links.append(link);
      }
      showState(data);
      if (typeof refresh === 'function') refresh().catch(error => { message.textContent = error.message; });
    } catch (error) {
      newlyOpened.forEach(w => {
        if (w && !w.closed && w.location.href === 'about:blank') {
          w.close();
        }
      });
      message.textContent = error.message;
      button.disabled = false;
    } finally {
      starting = false;
    }
  };
})();
