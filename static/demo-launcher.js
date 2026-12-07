// One administrator click opens four independent client views and submits four images.
(() => {
  const button = document.getElementById('demo-start');
  let starting = false;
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
  button.onclick = async () => {
    if (starting) return;
    starting = true;
    button.disabled = true;
    const message = document.getElementById('demo-message');
    message.textContent = '正在向共用服务提交演示，并打开四个客户端窗口…';
    const links = document.getElementById('demo-links');
    links.replaceChildren();
    try {
      const width = Math.floor(screen.availWidth / 2);
      const height = Math.floor(screen.availHeight / 2);
      for (let i = 0; i < 4; i++) {
        if (!windows[i] || windows[i].closed) {
          windows[i] = window.open('about:blank', `os-client-${i}`,
            `popup,width=${width},height=${height},left=${(i%2)*width},top=${Math.floor(i/2)*height}`);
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
      for (let index = 0; index < 4; index++) {
        const url = `/?demo_slot=${index}&demo_run=${encodeURIComponent(data.run_id)}`;
        const client = windows[index];
        if (client && !client.closed) client.location.href = url;
        const link = document.createElement('a');
        link.href = url; link.target = '_blank'; link.rel = 'noopener';
        link.textContent = `打开客户端 ${index + 1}`; links.append(link);
      }
      message.textContent = '四个客户端正在分别登录并提交图片；主页面队列与共用时间轴同步显示。若窗口被拦截，请使用下方链接。';
      if (typeof refresh === 'function') refresh().catch(error => { message.textContent = error.message; });
      // Stay disabled until this run ends. A single click owns exactly four windows.
      while (true) {
        await new Promise(resolve => setTimeout(resolve, 1000));
        const stateResponse = await fetch('/api/demo');
        const state = await stateResponse.json();
        if (!stateResponse.ok) throw Error(state.error || '状态查询失败');
        if (state.state === 'complete' || state.state === 'failed') {
          message.textContent = state.jobs?.every(job => job.verification?.passed) ? '四张图片处理完成，拼图校验通过；主页面可查看全部执行记录。' : '演示结束，请查看各客户端结果。';
          break;
        }
      }
    } catch (error) {
      windows.forEach(w => {
        if (w && !w.closed && w.location.href === 'about:blank') {
          w.document.body.textContent = `启动失败：${error.message}`;
        }
      });
      message.textContent = error.message;
    } finally {
      starting = false;
      button.disabled = false;
    }
  };
})();
