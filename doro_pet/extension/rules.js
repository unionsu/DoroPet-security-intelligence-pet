// rules.js —— 风险规则引擎：检测信号 + 加权评分
// 三类注入（XSS / SQL 注入 / 命令注入）+ 传输安全，权重可解释、可扩展
(function () {
  'use strict';

  const W = {
    REFLECT_ACTIVE: 60,   // 用户输入未编码原样回显，且含活动载荷（script/事件句柄/SQL 恒真/管道命令）——单条即高危
    REFLECT_PLAIN: 15,    // 用户输入原样回显（无活动载荷）
    INLINE_SCRIPT: 15,    // 页面存在内联 <script>
    EVENT_HANDLER: 15,    // 标签上带 on* 事件句柄
    JS_URI: 15,           // javascript: 伪协议
    SQL_ERROR: 35,        // 数据库报错特征回显
    CMD_ECHO: 35,         // 命令执行结果回显特征
    VGG_MALICIOUS: 20,    // VGG 载荷分类器判定恶意
    INSECURE_PWD: 10      // http 明文页含密码框
  };

  // 活动载荷特征（来自本组 18 组用例 + 公开 payload 字典）
  const ACTIVE_PAYLOAD = [
    /<script/i,
    /\bon(error|load|click|mouseover|focus|toggle)\s*=/i,
    /javascript\s*:/i,
    /\b(?:or|and)\b\s*('|')?\s*\d+\s*('|')?\s*=\s*('|')?\s*\d+/i,
    /union\s+(all\s+)?select/i,
    /;\s*(whoami|ls|cat|id|dir|ping)\b/i,
    /&&\s*(whoami|ls|cat|id|dir|ping)\b/i,
    /\|\s*(whoami|ls|cat|id|dir|ping)\b/i,
    /\|\|\s*(whoami|ls|cat|id|dir|ping)\b/i,
    /`[^`]*\b(whoami|id|cat)\b/i
  ];

  const SQL_ERRORS = [
    /you have an error in your sql syntax/i,
    /warning:.*\bmysql_/i,
    /unclosed quotation mark/i,
    /sqlite3?::query\(\)|sqlstate/i,
    /ora-\d{5}/i,
    /postgresql.*error/i
  ];

  const CMD_ECHO = [
    /\buid=\d+\(.*?\)\s+gid=\d+/i,          // Linux id 命令回显
    /\bPING\s+\S+\s*\(\d+\.\d+\.\d+\.\d+\)/i, // ping 回显
    /nt\s*authority\\system/i,               // Windows whoami /priv
    /C:\\Users\\[^\s<]+/i                    // Windows whoami 路径回显
  ];

  function findings(html, url, vggHit) {
    const out = [];
    const push = (k, weight, detail) => out.push({ key: k, weight, detail });

    // 1. 反射检测：URL 查询参数是否未编码出现在页面中
    // 注：浏览器解析后属性引号会被归一化（onerror=alert(1) → onerror="alert(1)"），
    //    故用去引号后的归一化文本比对，避免漏检
    const normHtml = html.replace(/["']/g, '');
    try {
      const qs = new URL(url).search;
      if (qs && qs.length > 1) {
        for (const [k, v] of new URLSearchParams(qs)) {
          if (!v || v.length < 2) continue;
          const decoded = decodeURIComponent(v.replace(/\+/g, ' '));
          if (normHtml.includes(decoded.replace(/["']/g, ''))) {
            const active = ACTIVE_PAYLOAD.some(re => re.test(decoded));
            // 良性参数（纯字母数字连字符下划线）回显不计分，避免正常站点误报
            const benign = /^[a-zA-Z0-9_\-\u4e00-\u9fa5]+$/.test(decoded);
            if (active) {
              push('REFLECT_ACTIVE', W.REFLECT_ACTIVE,
                   `参数 ${k}=${decoded.slice(0, 60)}（含活动载荷） 未编码回显`);
            } else if (!benign) {
              push('REFLECT_PLAIN', W.REFLECT_PLAIN,
                   `参数 ${k}=${decoded.slice(0, 60)} 未编码回显`);
            }
          }
        }
      }
    } catch (e) {}

    // 2. 内联脚本：仅统计“短小 + 含危险调用”的脚本（注入注入的载荷片段通常是短脚本；
    //    正常站点的大型业务脚本不计，避免误报）
    const INLINE_SUSPICIOUS = /alert\s*\(|document\.cookie|atob\s*\(|String\.fromCharCode|<script|on(error|load)\s*=/i;
    const scripts = html.match(/<script\b[^>]*>[\s\S]{0,4000}?<\/script>/gi) || [];
    const inline = scripts.filter(s => !/\bsrc\s*=/i.test(s));
    const maliciousInline = inline.filter(s => s.length < 600 && INLINE_SUSPICIOUS.test(s));
    if (maliciousInline.length) {
      push('INLINE_SCRIPT', W.INLINE_SCRIPT,
           `发现 ${maliciousInline.length} 段含载荷特征的内联脚本`);
    }

    // 3. 事件句柄：仅统计含危险 JS 调用的句柄（toggleTheme 等正常交互不算）
    const HANDLER_SUSPICIOUS = /alert\s*\(|eval\s*\(|document\.(cookie|write)|location\.href\s*=|window\.location|String\.fromCharCode|atob\s*\(|fetch\s*\(/i;
    const handlers = (html.match(/\son(error|load|click|mouseover|focus|toggle)\s*=\s*("[^"]*"|'[^']*'|\S+)/gi) || [])
      .filter(h => HANDLER_SUSPICIOUS.test(h));
    if (handlers.length) push('EVENT_HANDLER', W.EVENT_HANDLER,
           `发现 ${handlers.length} 处含危险调用的内联事件句柄，如 ${handlers[0].slice(0, 40)}`);

    // 4. javascript: 伪协议：排除 javascript:void(0) 等常规占位写法
    const jsuriAll = html.match(/(href|src)\s*=\s*("|')?\s*javascript\s*:\s*([^"'>\s]{0,120})/gi) || [];
    const jsuri = jsuriAll.filter(h => !/javascript\s*:\s*(void\s*\(\s*0?\s*\)|;|#|0)\s*("|')?$/i.test(h.trim()));
    if (jsuri.length) push('JS_URI', W.JS_URI, `发现 ${jsuri.length} 处 javascript: 伪协议链接`);

    // 5. SQL 报错特征
    for (const re of SQL_ERRORS) {
      const m = html.match(re);
      if (m) { push('SQL_ERROR', W.SQL_ERROR, `数据库报错信息回显：${m[0].slice(0, 50)}`); break; }
    }

    // 6. 命令回显特征
    for (const re of CMD_ECHO) {
      const m = html.match(re);
      if (m) { push('CMD_ECHO', W.CMD_ECHO, `疑似命令执行结果回显：${m[0].slice(0, 50)}`); break; }
    }

    // 7. VGG 模型判定（对所有提取到的可疑字符串打分）
    if (vggHit && vggHit.hit) {
      push('VGG_MALICIOUS', W.VGG_MALICIOUS,
           `VGG 载荷分类器判定恶意（置信度 ${(vggHit.prob * 100).toFixed(1)}%，样本：${vggHit.sample.slice(0, 40)}）`);
    }

    // 8. http 明文 + 密码框
    if (/^http:\/\//i.test(url) && /type\s*=\s*("|')?password/i.test(html)) {
      push('INSECURE_PWD', W.INSECURE_PWD, 'HTTP 明文传输页面包含密码输入框');
    }

    return out;
  }

  function score(findingsArr) {
    const total = findingsArr.reduce((s, f) => s + f.weight, 0);
    return Math.min(100, total);      // 封顶 100，避免显示 180/100
  }

  // 从页面提取可疑字符串交给 VGG 判定：只采“URL 参数值 + 含危险调用的事件句柄”
  // （不采内联脚本内容——真实站点的业务 JS 会造成模型误报）
  function suspiciousSamples(html, url) {
    const set = new Set();
    try {
      const qs = new URL(url).search;
      if (qs && qs.length > 1) {
        for (const v of new URLSearchParams(qs).values()) {
          if (v && v.length >= 3) set.add(decodeURIComponent(v.replace(/\+/g, ' ')).slice(0, 100));
        }
      }
    } catch (e) {}
    const HANDLER_SUSPICIOUS = /alert\s*\(|document\.(cookie|write)|location\.href\s*=|atob\s*\(|String\.fromCharCode/i;
    (html.match(/\son(error|load|click)\s*=\s*(\S{4,80})/gi) || [])
      .filter(h => HANDLER_SUSPICIOUS.test(h))
      .forEach(s => set.add(s.slice(0, 100)));
    return [...set].slice(0, 6);
  }

  window.WRG = { W, findings, score, suspiciousSamples };
})();
