// background.js —— 角标状态管理 + 向 Doro 桌宠推送高危告警
const PET_ENDPOINT = 'http://127.0.0.1:18777/alert';

// 本机接口令牌：安装/启动时由桌宠写进 token.js（内容形如 self.DORO_TOKEN = "..."）。
// 老版本没有这个文件，importScripts 会抛错——吞掉即可，桌宠端另有扩展来源兜底。
let DORO_TOKEN = '';
try { importScripts('token.js'); DORO_TOKEN = String(self.DORO_TOKEN || ''); } catch (e) {}

function doroHeaders(extra) {
  const h = Object.assign({ 'Content-Type': 'application/json' }, extra || {});
  if (DORO_TOKEN) h['X-Doro-Token'] = DORO_TOKEN;
  return h;
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  // 语义复核：规则层拿不准的混淆载荷，转交桌宠里配置的大模型判意图
  if (msg.type === 'WRG_AUDIT') {
    fetch('http://127.0.0.1:18777/audit', {
      method: 'POST',
      headers: doroHeaders(),
      body: JSON.stringify({ text: msg.text || '' })
    })
      .then(r => r.json())
      .then(d => sendResponse(d))
      .catch(() => sendResponse({ enabled: false, result: {} }));
    return true;  // 异步 sendResponse
  }
  if (msg.type === 'WRG_LEVEL' && sender.tab) {
    const lv = msg.level;
    const colors = { high: '#c0392b', medium: '#c98a1b', low: '#1a7f4b' };
    const badges = { high: '高', medium: '中', low: '低' };
    chrome.action.setBadgeText({ text: badges[lv] || '', tabId: sender.tab.id });
    chrome.action.setBadgeBackgroundColor({ color: colors[lv] || '#888', tabId: sender.tab.id });
    // 高危页面：推送给 Doro 桌宠（本地 HTTP，桌宠不在时静默失败）
    if (lv === 'high') {
      const payload = {
        url: sender.tab.url || '',
        level: msg.level,
        score: msg.score,
        findings: msg.findings || [],
        ts: Date.now()
      };
      fetch(PET_ENDPOINT, {
        method: 'POST',
        headers: doroHeaders(),
        body: JSON.stringify(payload)
      }).catch(() => {});
    }
    sendResponse({ ok: true });
  }
});
