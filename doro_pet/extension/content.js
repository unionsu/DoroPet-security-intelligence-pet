// content.js —— 页面扫描主逻辑：评分 → 三级处置（放行 / 警示条 / 全屏拦截）
(function () {
  'use strict';

  const LEVELS = {
    low:    { label: '低风险', color: '#1a7f4b', badge: '低' },
    medium: { label: '中风险', color: '#c98a1b', badge: '中' },
    high:   { label: '高风险', color: '#c0392b', badge: '高' }
  };

  function levelOf(score) {
    if (score >= 55) return 'high';
    if (score >= 30) return 'medium';
    return 'low';
  }

  function scan() {
    const html = document.documentElement.outerHTML;
    const url = location.href;
    const samples = window.WRG.suspiciousSamples(html, url);
    let vggHit = null;
    for (const s of samples) {
      const r = window.WRG_VGG.predict(s);
      if (r.hit) { vggHit = r; break; }
    }
    const fs = window.WRG.findings(html, url, vggHit);
    const sc = window.WRG.score(fs);
    return { url, score: sc, level: levelOf(sc), findings: fs, model: vggHit, time: Date.now() };
  }

  // ---------- 全屏拦截页（高危） ----------
  function esc(s) {
    return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function buildOverlay(result) {
    const lv = LEVELS.high;
    const items = result.findings.map(f =>
      `<li><b>+${f.weight}</b>　${esc(f.detail)}</li>`).join('');
    const el = document.createElement('div');
    el.id = 'wrg-block-overlay';
    el.style.cssText = 'position:fixed;inset:0;z-index:2147483647;background:#1b1f27;' +
      'font-family:"Microsoft YaHei",sans-serif;color:#e8eaf0;display:flex;align-items:center;justify-content:center;';
    el.innerHTML = `
      <div style="max-width:720px;background:#262c38;border-radius:14px;padding:36px 42px;
                  box-shadow:0 12px 48px rgba(0,0,0,.5);border:1px solid #3a4354;">
        <div style="display:flex;align-items:center;gap:14px;">
          <div style="width:52px;height:52px;border-radius:50%;background:${lv.color};
                      display:flex;align-items:center;justify-content:center;font-size:28px;">!</div>
          <div>
            <div style="font-size:24px;font-weight:700;">已拒绝访问该页面</div>
            <div style="font-size:13px;color:#9aa5b5;margin-top:2px;">
              浏览风险卫士 · 检测到 ${lv.label}（风险分 ${result.score}/100），可能存在注入类攻击</div>
          </div>
        </div>
        <div style="margin:20px 0 6px;font-size:14px;color:#c6cedb;">检测到的风险点：</div>
        <ul style="margin:0;padding-left:20px;font-size:13px;line-height:1.9;color:#d7dde8;">
          ${items || '<li>多项组合信号</li>'}
        </ul>
        <div style="margin-top:22px;display:flex;gap:12px;">
          <button id="wrg-back" style="flex:1;padding:11px 0;border:0;border-radius:8px;cursor:pointer;
                  background:${lv.color};color:#fff;font-size:15px;font-weight:600;">返回上一页</button>
          <button id="wrg-continue" style="flex:1;padding:11px 0;border:1px solid #4a5568;border-radius:8px;cursor:pointer;
                  background:transparent;color:#aeb8c8;font-size:14px;">我已知晓风险，仍要显示内容</button>
        </div>
        <div style="margin-top:14px;font-size:11px;color:#6d7889;">
          规则引擎 + VGG 载荷分类器（文本灰度图）联合判定 · WebRiskGuard v1.0</div>
      </div>`;
    return el;
  }

  function block(result) {
    if (document.getElementById('wrg-block-overlay')) return;
    const ov = buildOverlay(result);
    document.documentElement.appendChild(ov);
    document.getElementById('wrg-back').onclick = () => history.back();
    document.getElementById('wrg-continue').onclick = () => ov.remove();
    try { stopObserver && stopObserver(); } catch (e) {}
  }

  // ---------- 中风险顶部警示条 ----------
  function warnBar(result) {
    if (document.getElementById('wrg-warnbar')) return;
    const bar = document.createElement('div');
    bar.id = 'wrg-warnbar';
    bar.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:2147483646;' +
      'background:#c98a1b;color:#fff;font-family:"Microsoft YaHei",sans-serif;font-size:13px;' +
      'padding:8px 16px;box-shadow:0 2px 8px rgba(0,0,0,.25);';
    bar.innerHTML = `⚠ 本页面存在<b>中风险</b>信号（分 ${result.score}）：` +
      esc(result.findings.map(f => f.detail).join('；')).slice(0, 120) +
      `　<button id="wrg-dismiss" style="margin-left:8px;background:rgba(255,255,255,.25);border:0;
        color:#fff;padding:3px 10px;border-radius:5px;cursor:pointer;">知道了</button>`;
    document.documentElement.appendChild(bar);
    document.getElementById('wrg-dismiss').onclick = () => bar.remove();
  }

  // ---------- 上报角标 ----------
  function reportBadge(result) {
    try {
      chrome.runtime.sendMessage({ type: 'WRG_LEVEL', level: result.level, score: result.score,
                                   findings: result.findings });
    } catch (e) {}
  }

  // ---------- 大模型语义复核（规则盲区补位）----------
  // 黑名单认字符、大模型认意图：出现编码/注释拆分/多信号组合但规则分不够时，
  // 把可疑片段交给 Doro 桌宠里配置的大模型判一次，判恶意才升级拦截。
  // 桌宠没开 / 没配 Key / 请求失败时静默跳过，完全不影响原有检测。
  function maybeSemanticRecheck(result) {
    const plain = (result.url || '') + ' ' +
      (result.findings || []).map(f => f.detail || '').join(' ');
    const suspicious = /%3[ce]|&#x?0*3[ce]|\\u003[ce]|\/\*|onerror\s*=|union\s+select|<scr|javascript:/i.test(plain)
      || (result.findings || []).length >= 2
      || (Number(result.score) || 0) >= 20;
    if (!suspicious || semanticDone) return;
    semanticDone = true;   // 每个页面最多复核一次，省 token
    let samples = [];
    try {
      samples = window.WRG.suspiciousSamples(
        document.documentElement.outerHTML, location.href) || [];
    } catch (e) {}
    const text = location.href + '\n' + samples.slice(0, 8).join('\n') + '\n' +
      document.documentElement.outerHTML.slice(0, 1500);
    try {
      chrome.runtime.sendMessage({ type: 'WRG_AUDIT', text }, (resp) => {
        if (!resp || !resp.enabled || !resp.result || resp.result.label !== 'malicious') return;
        if (document.getElementById('wrg-block-overlay')) return;
        result.level = 'high';
        result.score = Math.max(Number(result.score) || 0, 70);
        result.findings = (result.findings || []).concat([{
          weight: 40,
          detail: '🤖 大模型语义审计：' + (resp.result.type || '注入意图') +
                  '（' + (resp.result.reason || '') + '）'
        }]);
        try { chrome.storage.local.set({ lastResult: result }); } catch (e) {}
        reportBadge(result);
        block(result);
      });
    } catch (e) {}
  }

  // ---------- 主流程 ----------
  let stopObserver = null;
  let semanticDone = false;
  function main() {
    const result = scan();
    reportBadge(result);
    try { chrome.storage.session?.set({ lastResult: result }); } catch (e) {}
    try { chrome.storage.local.set({ lastResult: result }); } catch (e) {}

    if (result.level === 'high') { block(result); return; }
    if (result.level === 'medium') warnBar(result);
    maybeSemanticRecheck(result);

    // SPA / 动态注入：监听 DOM 变化做增量复扫（节流 2s）
    let timer = null;
    const mo = new MutationObserver(() => {
      if (timer) return;
      timer = setTimeout(() => {
        timer = null;
        if (document.getElementById('wrg-block-overlay')) return;
        const r2 = scan();
        reportBadge(r2);
        if (r2.level === 'high') block(r2);
        else if (r2.level === 'medium') warnBar(r2);
      }, 2000);
    });
    mo.observe(document.documentElement, { childList: true, subtree: true });
    stopObserver = () => mo.disconnect();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', main);
  } else {
    main();
  }
})();
