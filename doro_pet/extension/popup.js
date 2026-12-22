// popup.js —— 展示当前页扫描结果 + 自检（Doro 是否在线）
function levelOf(lv) {
  return { high: ['高风险', '#c0392b'], medium: ['中风险', '#c98a1b'], low: ['低风险', '#1a7f4b'] }[lv]
    || ['未知', '#888'];
}

function showResult(lastResult) {
  const bd = document.getElementById('bd');
  if (!lastResult) {
    bd.innerHTML = '<div class="none">暂无扫描结果。</div>' +
      '<div class="hint">如果刚装好扩展，请<b>刷新页面</b>后再看（扫描只在页面加载时运行）。</div>';
    return;
  }
  const lv = levelOf(lastResult.level);
  const items = (lastResult.findings || [])
    .map(f => `<li><b>+${f.weight}</b> ${f.detail}</li>`).join('')
    || '<li>未发现注入类风险信号</li>';
  const model = lastResult.model && lastResult.model.hit
    ? `<li style="color:#a9c6ff">🤖 VGG 判定恶意（${(lastResult.model.prob * 100).toFixed(1)}%）</li>` : '';
  const time = lastResult.time ? new Date(lastResult.time).toLocaleTimeString('zh-CN') : '';
  bd.innerHTML = `
    <div class="lv">当前页面：${lv[0]}　<b style="background:${lv[1]}">风险分 ${lastResult.score}</b></div>
    <ul>${items}${model}</ul>
    <div class="hint">扫描时间 ${time}　页面：${(lastResult.url || '').slice(0, 42)}</div>`;
}

function checkDoro() {
  const el = document.createElement('div');
  el.className = 'doro';
  el.textContent = '正在检测 Doro 桌宠…';
  document.getElementById('bd').appendChild(el);
  const okText = '✅ Doro 桌宠在线，高危页面会弹出告警卡片';
  const badText = '⚠ 未检测到 Doro 桌宠。扩展仍会拦截，但不会有卡通告警——请先双击「DoroPet.exe」';
  const timer = setTimeout(() => { el.className = 'doro bad'; el.innerHTML = badText; }, 1500);
  fetch('http://127.0.0.1:18777/ping', { cache: 'no-store' })
    .then(r => r.text())
    .then(txt => {
      clearTimeout(timer);
      if (!txt.includes('doro-alive')) throw new Error('no');
      el.className = 'doro ok';
      el.innerHTML = okText;
    })
    .catch(() => {
      clearTimeout(timer);
      el.className = 'doro bad';
      el.innerHTML = badText;
    });
}

chrome.storage.local.get('lastResult', ({ lastResult }) => {
  showResult(lastResult);
  checkDoro();
});
