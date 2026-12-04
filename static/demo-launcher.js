// One administrator click opens four independent client views and submits four images.
(() => {
  const button = document.getElementById('demo-start');
  let starting = false;
  let windows = [];
  const defaultNames = ['normal.ppm', 'normal-2.ppm', 'normal-3.ppm', 'normal-4.ppm'];
  const inputs = [...document.querySelectorAll('.demo-source')];
  inputs.forEach((input, index) => input.addEventListener('change', () => {
    const status = input.parentElement.querySelector('.sample-source');
    status.textContent = input.files[0]
      ? `本次使用上传文件：${input.files[0].name}`
      : `未选择文件时使用内置样例：${defaultNames[index]}`;
  }));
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
    let admitted = false;
    message.textContent = '正在启动独立演示服务并打开四个客户端监视窗口…';
    try {
      const width = Math.floor(screen.availWidth / 2);
      const height = Math.floor(screen.availHeight / 2);
      for (let i = 0; i < 4; i++) {
        if (!windows[i] || windows[i].closed) {
          windows[i] = window.open(`/worker.html?slot=${i}`, `os-client-${i}`,
            `popup,width=${width},height=${height},left=${(i%2)*width},top=${Math.floor(i/2)*height}`);
        }
        if (!windows[i]) throw Error('请允许本站弹出窗口，再点击启动。');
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
      if (data.jobs?.length !== 4) throw Error('服务未返回四个作业编号');
      admitted = true;
      message.textContent = '四个作业已通过独立 TCP 客户端连接提交；四个窗口用于分别观察作业状态。';
      // Stay disabled until this run ends. A single click owns exactly four windows.
      while (true) {
        await new Promise(resolve => setTimeout(resolve, 1000));
        const stateResponse = await fetch('/api/demo');
        const state = await stateResponse.json();
        if (!stateResponse.ok) throw Error(state.error || '状态查询失败');
        if (state.state === 'complete' || state.state === 'failed') {
          message.textContent = state.jobs?.every(job => job.verification?.passed) ? '四张图片处理完成，拼图校验通过。' : '演示结束，请查看各客户端结果。';
          break;
        }
      }
    } catch (error) {
      if (!admitted) {
        windows.forEach(w => { if (w && !w.closed) w.close(); });
        windows = [];
      }
      message.textContent = error.message;
    } finally {
      starting = false;
      button.disabled = false;
    }
  };
})();
