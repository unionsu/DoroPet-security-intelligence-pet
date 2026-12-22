# -*- coding: utf-8 -*-
"""Doro 智能安全桌宠
- 透明像素 Doro 桌宠：可拖拽 / 待机浮动动画 / 托盘菜单
- MiniMax 大模型对话：安全顾问人设，带上下文
- 风险告警接收：本地 HTTP 监听 127.0.0.1:18777，接收 WebRiskGuard Edge 扩展推送，
  弹出风险卡片，并可让 Doro 用大白话解释风险与防御建议
用法：python doro_pet.py
"""
import hmac
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PyQt5.QtCore import (Qt, QTimer, QUrl, QPoint, QRect, QSize, pyqtSignal,
                          QObject, QThread, QPropertyAnimation, QEasingCurve, QEvent)
from PyQt5.QtGui import (QPixmap, QPainter, QColor, QFont, QIcon, QBrush, QPen,
                         QPolygon, QTextCursor, QTransform, QCursor, QDesktopServices)
from PyQt5.QtWidgets import (QApplication, QWidget, QLabel, QSystemTrayIcon, QMenu,
                             QAction, QTextBrowser, QLineEdit, QPushButton, QVBoxLayout,
                             QHBoxLayout, QFrame, QDialog, QSlider, QSpinBox,
                             QCheckBox, QDialogButtonBox, QGridLayout, QInputDialog,
                             QMessageBox, QLayout)

from voice_io import VoiceInput, Speaker
try:
    from PyQt5.QtMultimedia import QMediaPlayer, QMediaContent
    HAS_QTMEDIA = True
except Exception:
    HAS_QTMEDIA = False

# 打包成 exe 后：可写配置在 %APPDATA%\DoroPet，只读资源在 _MEIPASS
FROZEN = bool(getattr(sys, 'frozen', False))
BASE = os.path.dirname(sys.executable) if FROZEN else os.path.dirname(os.path.abspath(__file__))
RES = getattr(sys, '_MEIPASS', BASE)
ASSETS = os.path.join(RES, 'assets')

import config_manager as cm
import llm_client
import setup_ui
import live2d_view
import live2d_audio
import env_doctor
import site_learning
import sys_guard
import task_agent
import settings_chat
import demo_mode
import file_assistant
import file_ui
import doro_rivals as rivals               # 竞品功能移植：代理监视 / 脱敏 / 防漏 / 隐私守护
import update_client as upd
import doro_plus as dp

CFG = cm.load_config()      # 全局配置字典：设置中心直接改它，cm.save_config 落盘

# 主题色：聊天框 / 体检卡 / 文件管家共用一套粉
PINK = '#FF9FC6'
DEEP = '#E074A0'
INK = '#2F3A46'

SYSTEM_PROMPT = (
    "你是 Doro，一只住在用户桌面上的粉色像素小生物，也是用户的随身安全顾问。"
    "说话简短活泼，偶尔用一点颜文字，但技术内容要准确。"
    "用户问安全问题时，用大白话解释并给出可操作的建议；"
    "收到浏览器防护推送的风险告警时，解释为什么危险、该怎么处理。"
    "用户问能不能改设置时，告诉他直接说「CPU 阈值调到 95」「关闭主机监控」"
    "「查看我的设置」即可，不需要打开设置中心，也不需要 API Key。"
    "你无法自己修改任何设置：绝不要说「已经帮你改好了」「已缩到最小」这类话，"
    "真正生效的修改一律由本地设置指令完成，你只负责解释说法。"
    "日常闲聊也友好回应。回答控制在 150 字以内。"
)


def pet_chat(messages):
    """聊天走统一模型接入层；没配 Key 时由它给出友好提示"""
    return llm_client.chat(CFG, messages)

# ---------------- 告警桥（HTTP 线程 -> Qt 主线程） ----------------
class AlertBridge(QObject):
    alertReceived = pyqtSignal(dict)

BRIDGE = AlertBridge()

class SysBridge(QObject):
    """主机监控在后台线程采集，通过 Qt 信号把告警 / 主动搭话送回主线程（不卡动画）"""
    finding = pyqtSignal(dict)
    proactive = pyqtSignal(dict)

SYS_BRIDGE = SysBridge()

def _is_ext_origin(origin):
    """是不是浏览器扩展来源（插件后台/弹窗的 fetch 会带 chrome-extension:// 的 Origin）。

    网页 JS 无法伪造 Origin（它是浏览器强制写入的禁改头），所以「只认扩展来源」
    能挡住任意网站调用本机 18777 接口。
    """
    o = str(origin or '').strip().lower()
    return o.startswith(('chrome-extension://', 'moz-extension://',
                         'edge-extension://', 'extension://'))


class AlertHandler(BaseHTTPRequestHandler):
    def _cors(self):
        # 只在来源确实是浏览器扩展时回显它的 Origin；普通网页一律不发 CORS 头，
        # 浏览器就会拦截网页对响应的读取。通用 '*' 会让任何网站都能读设置、伪造告警。
        origin = (self.headers.get('Origin') or '').strip()
        if _is_ext_origin(origin):
            self.send_header('Access-Control-Allow-Origin', origin)
            self.send_header('Vary', 'Origin')
            self.send_header('Access-Control-Allow-Headers', 'Content-Type, X-Doro-Token')
            self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')

    def _authorized(self):
        """本机接口鉴权：共享 token 或「浏览器扩展来源」二者其一。

        - token：配置里首次启动自动生成的 http_token（X-Doro-Token 头），
          MCP 桥 / 演示推送 / 新插件都带上；
        - 兼容老版已装插件（还没 token.js，不发 token）：它请求的 Origin 是
          chrome-extension://…，放行；普通网页 Origin 是 https://…，被拦。
        """
        tok = str(CFG.get('http_token') or '').strip()
        got = (self.headers.get('X-Doro-Token') or '').strip()
        if tok and got and hmac.compare_digest(got, tok):
            return True
        return _is_ext_origin(self.headers.get('Origin') or '')

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header('Content-Length', '0')
        self.end_headers()

    def do_GET(self):
        """扩展探活 + 站点决策查询 + WorkBuddy MCP 只读接口"""
        if self.path.startswith('/status'):
            if not self._authorized():
                self._json_reply({'ok': False, 'error': 'unauthorized'}, code=401)
                return
            self._json_reply(mcp_status())
            return
        if self.path.startswith('/settings'):
            if not self._authorized():
                self._json_reply({'ok': False, 'error': 'unauthorized'}, code=401)
                return
            self._json_reply(mcp_public_settings())
            return
        if self.path.startswith('/site-decision'):
            if not self._authorized():
                self._json_reply({'ok': False, 'error': 'unauthorized'}, code=401)
                return
            host = ''
            try:
                from urllib.parse import urlparse, parse_qs
                host = (parse_qs(urlparse(self.path).query).get('host') or [''])[0]
            except Exception:
                pass
            soft, dec = False, None
            try:
                probe = ('https://' + host) if host else ''
                dec = site_learning.decision_for(CFG, probe)
                soft = site_learning.soft_mode(CFG, probe)
            except Exception:
                pass
            self._json_reply({'host': host, 'soft': bool(soft),
                              'decision': dec or ''})
            return
        # /ping 探活保持公开：只回固定串 doro-alive（自检 / 单实例探测 / 弹窗都在用）
        body = b'doro-alive'
        self.send_response(200)
        self._cors()
        self.send_header('Content-Type', 'text/plain; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json_reply(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self._cors()
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if not self._authorized():
            self._json_reply({'ok': False, 'error': 'unauthorized'}, code=401)
            return
        try:
            n = int(self.headers.get('Content-Length', 0))
            payload = json.loads(self.rfile.read(n).decode('utf-8'))
            # 语义复核：插件在规则层拿不准时，把可疑片段交给大模型判意图
            if self.path.startswith('/audit'):
                res = llm_client.semantic_audit(CFG, payload.get('text', ''))
                self._json_reply({'enabled': bool(res), 'result': res or {}})
                return
            BRIDGE.alertReceived.emit(payload)
            self.send_response(200)
        except Exception:
            self.send_response(400)
        self._cors()
        self.send_header('Content-Length', '2')
        self.end_headers()
        self.wfile.write(b'ok')

    def log_message(self, *a):
        pass

def start_listener(port):
    try:
        ThreadingHTTPServer(('127.0.0.1', port), AlertHandler).serve_forever()
    except OSError:
        pass  # 端口被占（可能已开着一个桌宠），跳过监听

# ---------------- WorkBuddy MCP 只读接口 ----------------
# 只暴露运行摘要与脱敏设置：绝不返回 API Key、服务端点、站点记忆内容，
# 也不提供写配置 / 结束进程 / 模拟键鼠之类的动作（沿用 task_agent 的授权边界）。
_MCP_PUBLIC_KEYS = (
    'version', 'alert_port', 'pet_scale', 'bubble_scale', 'chat_font',
    'mute_all', 'appearance', 'start_minimized', 'site_learn_enabled',
    'site_soft_hint', 'sys_guard_enabled', 'sys_watch_cpu', 'sys_watch_proc',
    'sys_watch_net', 'sys_cpu_pct', 'sys_proc_cpu_pct', 'sys_net_kbps',
    'upd_enabled', 'upd_check_on_start', 'proactive_enabled',
)


def mcp_public_settings():
    """MCP 用：配置白名单快照，读内存 CFG，不写盘、不解密 Key。"""
    return {
        'settings': {k: CFG.get(k) for k in _MCP_PUBLIC_KEYS if k in CFG},
        'site_memory_hosts': len(CFG.get('site_memory') or {}),
        'note': '只读白名单；不含 API Key、服务端点、站点记忆内容',
    }


def mcp_status():
    """MCP 用：运行快照，只做本机采样，不碰配置、不写盘。"""
    out = {
        'online': True,
        'ts': time.time(),
        'version': getattr(upd, 'CURRENT_VERSION', ''),
        'alert_port': int(CFG.get('alert_port', 18777) or 18777),
        'sys_guard_enabled': bool(CFG.get('sys_guard_enabled', True)),
    }
    try:
        out['llm_configured'] = bool(llm_client.configured(CFG))
    except Exception:
        out['llm_configured'] = False
    try:
        import psutil
        net = psutil.net_io_counters()
        out.update({
            'cpu_pct': float(psutil.cpu_percent(interval=None)),
            'mem_pct': float(psutil.virtual_memory().percent),
            'net_sent_mb': round(net.bytes_sent / 1048576, 1),
            'net_recv_mb': round(net.bytes_recv / 1048576, 1),
            'procs': len(psutil.pids()),
        })
    except Exception:
        out['psutil'] = False
    return out

# ---------------- 圆角卡片窗基类 ----------------
def rounded_frame(w, h, bg=(255, 255, 255, 242), border=(255, 159, 198)):
    f = QFrame()
    f.setFixedSize(w, h)
    f.setStyleSheet(
        f"QFrame{{background:rgba({bg[0]},{bg[1]},{bg[2]},{bg[3]});"
        f"border:2px solid rgb({border[0]},{border[1]},{border[2]});border-radius:14px;}}")
    return f


def popup_size(kind):
    """聊天框 / 告警卡的尺寸：基准紧凑尺寸 × 设置里的「弹窗大小」，
    再夹进屏幕范围（超屏自动缩小，绝不超出桌面）。"""
    scr = QApplication.desktop().availableGeometry()
    sc = max(0.6, min(2.0, float(CFG.get('bubble_scale', 1.0) or 1.0)))
    if kind == 'bubble':
        bw, bh = int(560 * sc), int(432 * sc)   # 100% = 560×432
    elif kind == 'site':
        bw, bh = int(560 * sc), int(460 * sc)   # 站点分析卡，同样跟随弹窗大小
    elif kind == 'task':
        bw, bh = int(580 * sc), int(470 * sc)   # 任务卡（指令 + 计划 + 确认 + 结果）
    elif kind == 'demo':
        bw, bh = int(600 * sc), int(500 * sc)   # 一键演示卡（只读，带下一幕/结束）
    else:                                        # alert
        bw, bh = int(520 * sc), int(380 * sc)   # 100% = 520×380
    return (max(320, min(bw, scr.width() - 60)),
            max(260, min(bh, scr.height() - 100)))

# ---------------- 气泡聊天窗（v2.9.7：对话气泡 + 吸附桌宠） ----------------
TAIL_H = 16          # 尾巴占位：上下各留一条，气泡在桌宠上方或下方都不用改窗口大小


def _esc(t):
    return (str(t).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;'))


class ElidedLabel(QLabel):
    """标题 / 副标题：太长了自动省略，绝不把聊天框撑宽。"""

    def __init__(self, text='', parent=None):
        super().__init__(parent)
        self._full = ''
        self.setText(text)

    def setText(self, text):
        self._full = text or ''
        super().setText(self._elide(self._full))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        super().setText(self._elide(self._full))

    def minimumSizeHint(self):
        s = super().minimumSizeHint()
        return QSize(0, s.height())

    def _elide(self, text):
        try:
            return self.fontMetrics().elidedText(text, Qt.ElideRight, max(40, self.width()))
        except Exception:
            return text


class FlowLayout(QLayout):
    """自动换行的横向布局：聊天框缩小时快捷按钮换行，而不是把窗口撑宽。"""

    def __init__(self, parent=None, margin=0, spacing=6):
        super().__init__(parent)
        self._items = []
        self.setContentsMargins(margin, margin, margin, margin)
        self.setSpacing(spacing)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _do_layout(self, rect, test_only):
        x, y, line_h = rect.x(), rect.y(), 0
        for item in self._items:
            w, h = item.sizeHint().width(), item.sizeHint().height()
            if line_h > 0 and x + w > rect.right() + 1:
                x = rect.x()
                y += line_h + self.spacing()
                line_h = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), QSize(w, h)))
            x += w + self.spacing()
            line_h = max(line_h, h)
        return y + line_h - rect.y()


class ChatBubble(QWidget):
    """聊天框。

    v2.9.7 改了两件事：
    1. 外观：对话气泡（我靠右粉色、Doro 靠左白色）+ 头像 + 状态行 + 快捷按钮。
    2. 不再和桌宠「分离」：默认吸附在桌宠身上（带指向它的小尾巴），桌宠走动、
       趴边、换模型时都跟着；点 📌 可以脱离成独立窗口，再点一次吸回去。
    """
    replyReady = pyqtSignal(str)

    def __init__(self, pet):
        # Qt.Tool = WS_EX_TOOLWINDOW：聊天框不占任务栏按钮
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.pet = pet
        self.history = []            # [{"role","content"}]
        self._pending_reset = False  # 恢复默认设置的二次确认
        self._last_setting_key = None
        self.attached = bool(CFG.get('chat_attach', True))
        self.user_moved = not self.attached   # 兼容旧字段：脱离 = 用户自己摆
        self.offset = None            # 吸附时相对桌宠左上角的偏移（拖过才有的）
        _off = CFG.get('chat_offset')
        if self.attached and isinstance(_off, (list, tuple)) and len(_off) == 2:
            try:
                self.offset = QPoint(int(_off[0]), int(_off[1]))
            except Exception:
                self.offset = None
        self.tail = 'down'            # down = 气泡在桌宠上方，尾巴朝下
        self.tail_x = 0
        self._drag_off = None
        self.replyReady.connect(self._render_reply)
        self.build_ui()

    # ---------------------------------------------------------------- 界面
    def build_ui(self):
        self.font_px = int(CFG.get('chat_font', 20))
        self.frame = QFrame()
        self.frame.setFixedSize(*popup_size('bubble'))
        self.frame.setStyleSheet(
            'QFrame{background:qlineargradient(x1:0,y1:0,x2:0,y2:1,'
            'stop:0 rgba(255,255,255,248), stop:1 rgba(255,244,249,248));'
            'border:2px solid #FFB3D1;border-radius:18px;}')
        lay = QVBoxLayout(self.frame)
        lay.setContentsMargins(16, 12, 16, 14)
        lay.setSpacing(8)

        # ---- 头部：头像 + 名字 + 状态 + 图钉 / 播报 / 关闭 ----
        head = QHBoxLayout()
        head.setSpacing(8)
        self.avatar = QLabel()
        self.avatar.setFixedSize(40, 40)
        pm = None
        try:
            raw = getattr(pet_holder(self), 'raw', None)
            if raw and raw.get('normal') is not None and not raw['normal'].isNull():
                pm = raw['normal'].scaled(40, 40, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        except Exception:
            pm = None
        if pm is not None:
            self.avatar.setPixmap(pm)
        else:
            self.avatar.setText('🐾')
            self.avatar.setAlignment(Qt.AlignCenter)
        self.avatar.setStyleSheet(
            'QLabel{background:#FFE3EC;border:2px solid #FFB3D1;border-radius:20px;'
            'font-size:20px;}')
        names = QVBoxLayout()
        names.setSpacing(0)
        self.title = ElidedLabel('Doro · 你的安全顾问')
        self.sub = ElidedLabel('')
        names.addWidget(self.title)
        names.addWidget(self.sub)

        self.pin_btn = QPushButton('📌')
        self.pin_btn.setFixedSize(36, 34)
        self.pin_btn.setCursor(Qt.PointingHandCursor)
        self.pin_btn.clicked.connect(self.toggle_pin)
        self.tts_btn = QPushButton('🔊')
        self.tts_btn.setFixedSize(36, 34)
        self.tts_btn.setCursor(Qt.PointingHandCursor)
        self.tts_btn.setToolTip('开/关语音播报（Doro 会把回复读出来）')
        self.tts_btn.clicked.connect(self.toggle_tts)
        self.close_btn = QPushButton('×')
        self.close_btn.setFixedSize(34, 34)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setToolTip('收起聊天框（也可以按 Esc，或再右键点一下 Doro）')
        self.close_btn.clicked.connect(self.hide)
        head.addWidget(self.avatar)
        head.addLayout(names)
        head.addStretch(1)
        head.addWidget(self.pin_btn)
        head.addWidget(self.tts_btn)
        head.addWidget(self.close_btn)
        lay.addLayout(head)

        # ---- 快捷按钮：文件管家四个页签 + 拖文件提示 ----
        chips = FlowLayout(spacing=6)
        self.chips = []
        for text, tip, fn in (
                ('🔍 找文件', '按名称 / 类型 / 大小 / 时间找文件',
                 lambda: self._hub('search')),
                ('🧹 清理', '看看哪些文件可以清（只列清单，删要你确认）',
                 lambda: self._hub('clean')),
                ('🏷 标注', '给文件打标签、写备注',
                 lambda: self._hub('tags')),
                ('📝 备忘', '随手记一条，到点提醒',
                 lambda: self._hub('memo')),
                ('📄 拖文件给我', '把文件拖到 Doro 身上，我告诉你它是什么、有没有风险',
                 self._hint_drop)):
            b = QPushButton(text)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            self.chips.append(b)
            chips.addWidget(b)
        lay.addLayout(chips)

        # ---- 对话区 ----
        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(True)
        lay.addWidget(self.view, 1)

        # ---- 语音输入状态条（按住说话 / 实时音量 / 取消）----
        self.voice_bar = QWidget()
        vb = QHBoxLayout(self.voice_bar)
        vb.setContentsMargins(8, 2, 4, 2)
        vb.setSpacing(6)
        self.voice_label = QLabel('🎤 正在聆听…')
        self.voice_label.setStyleSheet('color:#C05B87;font-size:15px;border:none;')
        vb.addWidget(self.voice_label, 1)
        b_cancel = QPushButton('取消')
        b_cancel.setFixedHeight(30)
        b_cancel.setStyleSheet(
            'QPushButton{background:#FFE3EC;color:#C05B87;border:none;border-radius:6px;'
            'padding:4px 12px;font-size:14px;}QPushButton:hover{background:#FFC9DE;}')
        b_cancel.clicked.connect(lambda: self.pet.voice.cancel())
        vb.addWidget(b_cancel)
        self.voice_bar.setStyleSheet(
            'QWidget{background:#FFF0F6;border:1px solid #F6C6DC;border-radius:8px;}')
        self.voice_bar.hide()
        lay.addWidget(self.voice_bar)

        # ---- 输入行 ----
        row = QHBoxLayout()
        row.setSpacing(6)
        self.mic_btn = QPushButton('🎤')
        self.mic_btn.setFixedSize(44, 42)
        self.mic_btn.setToolTip('按住说话，松手结束；短按一下锁定，再点一下结束')
        self.mic_btn.pressed.connect(self._mic_pressed)
        self.mic_btn.released.connect(self._mic_released)
        self._press_t = 0.0
        self._press_handled = False
        self._level_bar = '▁' * 8
        self._voice_sec = 0
        self.input = QLineEdit()
        self.input.setPlaceholderText('跟 Doro 说点什么…（Enter 发送）')
        self.input.returnPressed.connect(self.send)
        self.btn_send = QPushButton('发送')
        self.btn_send.setCursor(Qt.PointingHandCursor)
        self.btn_send.clicked.connect(self.send)
        row.addWidget(self.mic_btn)
        row.addWidget(self.input, 1)
        row.addWidget(self.btn_send)
        lay.addLayout(row)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, TAIL_H, 0, TAIL_H)
        outer.addWidget(self.frame)
        self.setFixedSize(self.frame.width(), self.frame.height() + 2 * TAIL_H)
        self._apply_font(self.font_px)
        self._sync_pin()
        self._append_html(self._msg_html(
            'doro', '你好呀，我是 Doro (๑•̀ㅂ•́)و\n'
                    '点我随时聊天；浏览网页遇到危险我会第一时间喊你！\n'
                    '把文件拖到我身上，我告诉你它是什么、有没有风险。'))
        # 拖动：卡片空白处与头部都能拖。正文 / 输入框 / 按钮不装，保证选字和点击照常。
        for w in (self.frame, self.title, self.avatar, self.sub):
            w.setCursor(Qt.SizeAllCursor)
            w.installEventFilter(self)

    # ---------------------------------------------------------------- 外观
    def _apply_font(self, px):
        self.font_px = int(px)
        n = self.font_px
        self.title.setStyleSheet(
            'border:none;color:%s;font-size:%dpx;font-weight:bold;' % (DEEP, n + 2))
        self.sub.setStyleSheet('border:none;color:#9AA0A8;font-size:%dpx;' % max(11, n - 7))
        self.view.setStyleSheet(
            'QTextBrowser{border:1px solid #FFE0EC;border-radius:14px;'
            'background:rgba(255,250,252,255);'
            'font-size:%dpx;color:%s;padding:10px;}' % (n, INK))
        self.input.setStyleSheet(
            'QLineEdit{border:1px solid #FFB3D1;border-radius:14px;padding:10px 14px;'
            'font-size:%dpx;background:white;}'
            'QLineEdit:focus{border:2px solid %s;}' % (n, PINK))
        self.btn_send.setStyleSheet(
            'QPushButton{background:%s;color:white;border:none;border-radius:14px;'
            'padding:10px 18px;font-size:%dpx;font-weight:bold;}'
            'QPushButton:hover{background:%s;}' % (PINK, n, DEEP))
        self.btn_send.setMinimumWidth(int(n * 2.8))
        self.mic_btn.setStyleSheet(
            'QPushButton{background:#FFE3EC;border:none;border-radius:12px;font-size:20px;}'
            'QPushButton:hover{background:#FFC9DE;}')
        for b in (self.pin_btn, self.tts_btn, self.close_btn):
            b.setStyleSheet(
                'QPushButton{background:transparent;border:none;font-size:18px;'
                'border-radius:9px;}QPushButton:hover{background:#FFD3E3;}')
        self.close_btn.setStyleSheet(
            'QPushButton{background:transparent;border:none;color:#C9A0B4;'
            'font-size:24px;font-weight:bold;border-radius:9px;}'
            'QPushButton:hover{background:#FFD3E3;color:#C0392B;}')
        for b in getattr(self, 'chips', []):
            b.setStyleSheet(
                'QPushButton{background:#FFF0F6;color:#C05B87;border:1px solid #F6C6DC;'
                'border-radius:13px;padding:4px 10px;font-size:%dpx;}'
                'QPushButton:hover{background:#FFD3E3;}' % max(11, n - 6))

    def set_font(self, px):
        self._apply_font(px)

    def apply_scale(self):
        """设置里改了弹窗大小后即时生效（保持屏幕内可见）"""
        self.frame.setFixedSize(*popup_size('bubble'))
        self.setFixedSize(self.frame.width(), self.frame.height() + 2 * TAIL_H)
        if self.isVisible():
            if self.attached:
                self.pet.place_bubble()
            else:
                self._clamp_to_screen()

    def _sync_pin(self):
        on = self.attached
        self.pin_btn.setText('📌' if on else '📍')
        self.pin_btn.setToolTip(
            '已吸附在 Doro 身上（点一下脱离成独立窗口）' if on
            else '已脱离（点一下吸回 Doro 身上）')

    def _sync_sub(self):
        try:
            if llm_client.configured(CFG):
                self.sub.setText('● 在线 · 本地指令不用 API')
            else:
                self.sub.setText('● 未配大模型 · 本地功能照常可用')
        except Exception:
            self.sub.setText('')

    # ---------------------------------------------------------------- 尾巴
    def set_tail(self, side, x):
        x = int(x)
        if side == self.tail and abs(x - self.tail_x) < 2:
            return
        self.tail, self.tail_x = side, x
        self.update()

    def paintEvent(self, e):
        """在卡片外画一个指向桌宠的小三角。"""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        cx = max(28, min(self.width() - 28, int(self.tail_x)))
        if self.tail == 'down':
            base, apex = self.height() - TAIL_H, self.height() - 1
        else:
            base, apex = TAIL_H, 1
        tri = QPolygon([QPoint(cx - 13, base), QPoint(cx + 13, base), QPoint(cx, apex)])
        p.setPen(Qt.NoPen)
        p.setBrush(QColor('#FFFFFF'))
        p.drawPolygon(tri)
        pen = QPen(QColor('#FFB3D1'))
        pen.setWidth(2)
        p.setPen(pen)
        p.drawLine(QPoint(cx - 13, base), QPoint(cx, apex))
        p.drawLine(QPoint(cx + 13, base), QPoint(cx, apex))

    # ---------------------------------------------------------------- 拖动
    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QEvent.MouseButtonPress and ev.button() == Qt.LeftButton:
            if self.attached:
                # 吸附时：拖聊天框 = 拖整组（桌宠、演示卡一起走），相对位置不变
                self.pet.begin_group_drag(ev.globalPos())
                self.pet.dragging = True
            else:
                self._drag_off = ev.globalPos() - self.pos()
            ev.accept()
        elif t == QEvent.MouseMove and (ev.buttons() & Qt.LeftButton):
            if self.attached:
                self.pet.update_group_drag(ev.globalPos())
            elif self._drag_off is not None:
                self.move(ev.globalPos() - self._drag_off)
            ev.accept()
        elif t == QEvent.MouseButtonRelease:
            if self.attached:
                self.pet.end_group_drag()
                self.pet.dragging = False
            elif self._drag_off is not None:
                self._drag_off = None
                self._clamp_to_screen()
                try:
                    CFG['chat_pos'] = [int(self.x()), int(self.y())]
                    cm.save_config(CFG)
                except Exception:
                    pass
            ev.accept()
        return False          # 不吞事件：标题 / 框架本身没有交互逻辑

    def toggle_pin(self):
        self.attached = not self.attached
        self.user_moved = not self.attached
        CFG['chat_attach'] = self.attached
        if self.attached:
            self.offset = None
            self.append_status('📌 已吸回 Doro 身上，它走我也走')
            try:
                self.pet.place_bubble()
            except Exception:
                pass
        else:
            self.append_status('📍 已脱离成独立窗口，Doro 走动时我不再跟着')
            try:
                CFG['chat_pos'] = [int(self.x()), int(self.y())]
            except Exception:
                pass
        self._sync_pin()
        try:
            cm.save_config(CFG)
        except Exception:
            pass

    def _clamp_to_screen(self):
        try:
            scr = QApplication.desktop().availableGeometry(self)
            x = max(scr.left() + 8, min(self.x(), scr.right() - self.width() - 8))
            y = max(scr.top() + 8, min(self.y(), scr.bottom() - self.height() - 8))
            if (x, y) != (self.x(), self.y()):
                self.move(x, y)
        except Exception:
            pass

    def apply_saved_pos(self):
        """脱离状态下：有记忆位置就摆回去；返回是否摆过。"""
        pos = CFG.get('chat_pos')
        if not (isinstance(pos, (list, tuple)) and len(pos) == 2):
            return False
        try:
            scr = QApplication.desktop().availableGeometry(self)
            x = max(scr.left() + 8, min(int(pos[0]), scr.right() - self.width() - 8))
            y = max(scr.top() + 8, min(int(pos[1]), scr.bottom() - self.height() - 8))
            self.move(x, y)
            return True
        except Exception:
            return False

    # ---------------------------------------------------------------- 气泡消息
    def _msg_html(self, who, text):
        n = self.font_px
        body = _esc(text).replace('\n', '<br>')
        if who == 'me':
            return ('<table width="100%%" cellspacing="0" cellpadding="0" style="margin:6px 0;">'
                    '<tr><td width="24%%"></td>'
                    '<td bgcolor="#F07AA8" style="color:#FFFFFF;padding:8px 12px;font-size:%dpx;">'
                    '%s</td></tr></table>' % (n, body))
        return ('<table width="100%%" cellspacing="0" cellpadding="0" style="margin:6px 0;">'
                '<tr><td width="7%%" valign="top" style="font-size:%dpx;color:%s;">🐾</td>'
                '<td bgcolor="#FFFFFF" style="color:%s;padding:8px 12px;font-size:%dpx;'
                'border:1px solid #FFD3E3;">%s</td>'
                '<td width="14%%"></td></tr></table>'
                % (max(10, n - 5), DEEP, INK, n, body))

    def _append_html(self, html):
        cur = self.view.textCursor()
        cur.movePosition(QTextCursor.End)
        cur.insertHtml(html)
        cur.insertHtml('<br>')
        self.view.setTextCursor(cur)
        self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().maximum())

    def _append_msg(self, who, text):
        self._append_html(self._msg_html(who, text))

    def append_status(self, text):
        """灰色状态行（语音识别进度、提示等）"""
        px = max(11, self.font_px - 3)
        self._append_html(
            '<p style="color:#9AA0A8;font-size:%dpx;margin:2px 0;">%s</p>'
            % (px, _esc(text)))

    def _hub(self, tab):
        fn = getattr(self.pet, 'open_file_hub', None)
        if fn is None:
            self.append_status('文件管家只在完整桌宠里可用')
            return
        fn(tab)

    def _hint_drop(self):
        self._append_msg('doro', '把文件直接拖到我身上就行～\n'
                                '我会告诉你：它是什么、里面有什么、有没有可疑点，'
                                '看完还能顺手打个标签。\n'
                                '（拖网址给我则是分析网站风险）')

    def toggle_tts(self):
        if CFG.get('mute_all', False):
            self.append_status('当前处于托盘「一键禁音」状态，先在托盘菜单解除禁音才能开启播报')
            return
        self.pet.speaker.enabled = not self.pet.speaker.enabled
        self.tts_btn.setText('🔊' if self.pet.speaker.enabled else '🔇')
        self.append_status('语音播报已开启 🔊' if self.pet.speaker.enabled
                           else '语音播报已关闭 🔇')

    def _show_local_result(self, parsed):
        """渲染设置/误报指令的执行结果：本地执行，不走大模型。"""
        res = settings_chat.apply(parsed, CFG, save=cm.save_config)
        title = res.get('title', '')
        lines = '\n'.join(str(x) for x in res.get('lines', []))
        self._append_msg('doro', (title + '\n' + lines).strip())
        self.append_status('（本地设置指令，无需 API Key）')
        # 改了影响外观/监控的项就立刻重新应用，不用来回开关窗口
        if res.get('changed') or parsed.get('op') in ('reset', 'unsuppress'):
            try:
                self.pet.apply_settings()
            except Exception as e:
                self.pet._log_err('settings_chat_apply', e)
            try:
                self.pet.a_mute.blockSignals(True)
                self.pet.a_mute.setChecked(bool(CFG.get('mute_all', False)))
                self.pet.a_mute.blockSignals(False)
            except Exception:
                pass
        if res.get('ok') and not CFG.get('mute_all', False):
            try:
                self.pet.speaker.speak(res.get('summary', ''))
            except Exception:
                pass

    def _render_local_hint(self):
        """没解析出来的设置指令：本地提示，不调模型、不假装已经改了。"""
        self._append_msg('doro', '这句我拿不准\n' +
                         '\n'.join(settings_chat.setting_hint_lines()))
        self.append_status('（本地设置指令，无需 API Key）')

    # ---------------------------------------------------------------- 文件管家指令
    def _run_file_command(self, fc):
        op = fc.get('op')
        if op == 'memo_add':
            m = file_assistant.add_memo(fc['text'], remind_at=fc.get('remind_at'))
            if not m:
                self._append_msg('doro', '要记点什么？直接说「记一下 xxx」。')
                return
            tail = '，到点我会提醒你' if m.get('remind_at') else ''
            self._append_msg('doro', '记好了：「%s」%s' % (m['text'], tail))
            return
        if op == 'memo_list':
            items = file_assistant.sorted_memos()[:8]
            if not items:
                self._append_msg('doro', '还没有备忘。直接说「记一下 xxx」就行。')
            else:
                self._append_msg('doro', '你的备忘：\n' + '\n'.join(
                    ('📌 ' if m.get('pinned') else '· ') + m['text'] for m in items))
            self._hub('memo')
            return
        if op == 'tag_list':
            rows = file_assistant.list_tagged()[:8]
            if not rows:
                self._append_msg('doro', '还没有标注。把文件拖给我，或在「找文件」里选中后点「打标签」。')
            else:
                self._append_msg('doro', '标过的文件：\n' + '\n'.join(
                    '· %s【%s】%s' % (r['name'], '、'.join(r['tags']) or '无标签',
                                      r['note']) for r in rows))
            self._hub('tags')
            return
        if op == 'find':
            self._hub('search')
            hub = getattr(self.pet, 'file_hub', None)
            if hub is not None:
                try:
                    hub.apply_query(fc.get('keyword') or '', fc.get('exts') or (),
                                    fc.get('days'), fc.get('min_size') or 0)
                except Exception:
                    pass
            self._append_msg('doro', '正在帮你找%s…结果在文件管家里。'
                             % (('「%s」' % fc.get('keyword')) if fc.get('keyword') else '文件'))
            return
        if op == 'scan' and fc.get('path'):
            fn = getattr(self.pet, 'inspect_files', None)
            if fn:
                fn([fc['path']])
            return
        self._hub('clean' if op == 'clean' else 'search')

    # ---------------------------------------------------------------- 发送
    def send(self):
        text = self.input.text().strip()
        if not text:
            return
        self.input.clear()
        self._append_msg('me', text)
        # 设置类指令：本地白名单解析，不需要 API Key，改完回读确认。
        # 必须在任务路由之前判断，否则「关闭主机监控」会被当成任务卡动作。
        if getattr(self, '_pending_reset', False) and any(
                k in text for k in ('确认', '确定', '执行', '就这么办')):
            parsed = {'op': 'reset', 'need_confirm': False}
            self._pending_reset = False
        else:
            parsed = settings_chat.parse(
                text, CFG, getattr(self.pet, 'last_sys_alert', None),
                getattr(self, '_last_setting_key', None))
        if parsed.get('op') != 'unknown':
            if parsed.get('op') == 'reset' and parsed.get('need_confirm'):
                self._pending_reset = True
                self.append_status(
                    '⚠ 恢复默认会改回所有可对话设置的初始值（API Key、站点记忆和误报静默不受影响）。'
                    '再发一句「确认恢复」我就执行。')
                return
            self._pending_reset = False
            self._show_local_result(parsed)
            # 记住本轮目标：「再小一点 / 缩到最小 / 恢复大小」不必每句重复「聊天框」
            k = parsed.get('key')
            if not k and parsed.get('parts'):
                k = parsed['parts'][0]['item']['key']
            if k:
                self._last_setting_key = k
            return
        # 护栏：明显是改设置的口语但没解析成功 → 本地给可照抄的说法，绝不送大模型。
        if settings_chat.looks_like_setting_command(text):
            self._render_local_hint()
            return
        # 文件管家指令：只读 / 打开面板 / 记一条备忘；删除必须回界面勾选确认。
        if CFG.get('file_assistant_enabled', True):
            fc = file_assistant.parse_command(text)
            if fc:
                self._run_file_command(fc)
                return
        # 指令分流：像「帮我体检一下」这种是让 Doro 做事，不是闲聊。
        if CFG.get('task_agent_enabled', True) and task_agent.is_command(text):
            self.append_status('（识别为任务指令，已交给任务卡执行）')
            try:
                self.pet.task_card.popup()
                self.pet.task_card._preset(text)
            except Exception:
                pass
            return
        self.history.append({'role': 'user', 'content': text})
        cur = self.view.textCursor()
        cur.movePosition(QTextCursor.End)
        self._pending_pos = cur.position()
        self.append_status('Doro 思考中…')
        msgs = list(self.history[-12:])
        threading.Thread(target=self._ask_from, args=(msgs,), daemon=True).start()

    # ---------- 语音输入交互 ----------
    def _mic_pressed(self):
        self._press_t = time.time()
        self._press_handled = False
        v = self.pet.voice
        if v.recording:                 # 再点一下 = 我说完了
            v.stop()
            self._press_handled = True
            return
        self.pet.start_voice()

    def _mic_released(self):
        if self._press_handled or CFG.get('voice_mode', 'push') != 'push':
            return
        short = time.time() - self._press_t < 0.35
        if short and self.pet.voice.recording:
            self.append_status('已锁定录音：说完停顿一下自动结束，或再点 🎤 / 点「取消」放弃')
        else:
            self.pet.voice.stop()

    def _on_voice_state(self, st):
        if st == 'listening':
            self._voice_sec = 0
            self._level_bar = '▁' * 8
            self.voice_bar.show()
            self.voice_label.setText('🎤 正在聆听… 00:00')
            self.mic_btn.setText('⏹')
            self.pet.mode = 'listen'
            self.pet.update()
        elif st == 'transcribing':
            self.voice_label.setText('⏳ 识别中…（本地离线模型，稍等几秒）')
            self.mic_btn.setText('🎤')
        else:
            self.voice_bar.hide()
            self.mic_btn.setText('🎤')
            if self.pet.mode == 'listen':
                self.pet.mode = 'normal'
                self.pet.update()

    def _update_voice_label(self):
        if self.voice_bar.isVisible():
            m, s = divmod(int(getattr(self, '_voice_sec', 0)), 60)
            self.voice_label.setText(
                f'🎤 正在聆听… {m:02d}:{s:02d} │{self._level_bar}│')

    def _on_voice_level(self, v):
        n = max(0, min(8, int(v * 9)))
        self._level_bar = '█' * n + '▁' * (8 - n)
        self._update_voice_label()

    def _on_voice_elapsed(self, sec):
        self._voice_sec = sec
        self._update_voice_label()

    def _ask_from(self, msgs):
        reply = pet_chat([{'role': 'system', 'content': SYSTEM_PROMPT}] + msgs)
        self.history.append({'role': 'assistant', 'content': reply})
        self.replyReady.emit(reply)   # 回主线程渲染

    def _render_reply(self, reply):
        # 用光标定位删掉"思考中…"那一行（undo 不可靠）
        cur = self.view.textCursor()
        pos = getattr(self, '_pending_pos', 0)
        cur.setPosition(pos)
        cur.movePosition(QTextCursor.End, QTextCursor.KeepAnchor)
        cur.removeSelectedText()
        cur.movePosition(QTextCursor.End)
        cur.insertHtml(self._msg_html('doro', reply) + '<br>')
        self.view.setTextCursor(cur)
        self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().maximum())
        self.pet.speaker.speak(reply)      # 语音播报这条回复

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            if self.pet.voice.recording:
                self.pet.voice.cancel()
            else:
                self.hide()
        else:
            super().keyPressEvent(e)

    def popup(self, seed=None):
        was_visible = self.isVisible()
        self._sync_sub()
        self.show()
        self.raise_()
        self.activateWindow()
        self.input.setFocus()
        if self.attached:
            try:
                self.pet.place_bubble()      # 贴着桌宠
            except Exception:
                pass
        elif not was_visible:
            self.apply_saved_pos()
        if seed:
            self._append_msg('doro', seed)
            self.history.append({'role': 'assistant', 'content': seed})


def pet_holder(bubble):
    """测试里的假桌宠没有头像素材，取不到就画个爪印。"""
    return getattr(bubble, 'pet', None)



# ---------------- 风险告警卡片 ----------------
class AlertCard(QWidget):
    def __init__(self, pet):
        # 同上：风险告警卡片也不进任务栏
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.pet = pet
        self.data = None
        self.frame = rounded_frame(*popup_size('alert'), bg=(255, 246, 240, 245), border=(232, 145, 45))
        f = self.frame
        lay = QVBoxLayout(f); lay.setContentsMargins(16, 14, 16, 14); lay.setSpacing(8)
        head = QLabel('⚠ Doro 发现高风险页面！')
        head.setStyleSheet("border:none;color:#C0392B;font-size:18px;font-weight:bold;")
        self.head = head
        lay.addWidget(head)
        self.url = QLabel(''); self.url.setWordWrap(True)
        self.url.setStyleSheet("border:none;color:#3C4655;font-size:14px;font-family:Consolas;")
        lay.addWidget(self.url)
        self.detail = QTextBrowser()
        self.detail.setStyleSheet(
            "QTextBrowser{border:none;background:rgba(255,255,255,220);border-radius:10px;"
            "font-size:15px;color:#3C4655;padding:10px;}")
        lay.addWidget(self.detail, 1)
        row = QHBoxLayout()
        b1 = QPushButton('让 Doro 解释')
        self.b_explain = b1
        b1.setStyleSheet("QPushButton{background:#E8912D;color:white;border:none;border-radius:10px;"
                         "padding:9px 14px;font-size:14px;font-weight:bold;}"
                         "QPushButton:hover{background:#C06A1F;}")
        b1.clicked.connect(self.explain)
        b2 = QPushButton('我知道了，别访问了')
        self.b_close2 = b2
        b2.setStyleSheet("QPushButton{background:#2E8B8B;color:white;border:none;border-radius:10px;"
                         "padding:9px 14px;font-size:14px;font-weight:bold;}")
        b2.clicked.connect(self.close_card)
        # 误报反馈：用户一键告诉 Doro「这条不用再报」，避免冷却一过又弹同样的卡
        b3 = QPushButton('🚫 误报，静默')
        self.b_fp = b3
        b3.setToolTip('只静默这一类告警，其他异常照常提醒；说「恢复告警」可撤销')
        b3.setStyleSheet("QPushButton{background:#F3E6EE;color:#8A6074;border:1px solid #E3BFD1;"
                         "border-radius:10px;padding:9px 10px;font-size:13px;font-weight:bold;}"
                         "QPushButton:hover{background:#FFD3E3;}")
        b3.clicked.connect(self.mark_false_positive)
        row.addWidget(b1); row.addWidget(b2); row.addWidget(b3)
        lay.addLayout(row)
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(f)

    def show_alert(self, data):
        self.data = data
        self.b_fp.setVisible(data.get('kind') == 'sys')
        from html import escape
        score = data.get('score', '?'); level = data.get('level', 'high')
        if data.get('kind') == 'sys':
            # 主机安全监控告警（进程 / CPU / 流量）：不显示页面，改显示对象与处置建议
            self.head.setText('🛡 主机安全监控 · ' + str(data.get('title', '发现异常')))
            self.url.setText(f"对象：{data.get('subject', '')}　｜　{data.get('time', '')}")
            items = ''.join(f'<li>{escape(str(f2.get("detail", "")))}</li>'
                            for f2 in data.get('findings', [])[:8])
            advice = escape(str(data.get('advice', '')))
            self.detail.setHtml(
                f'<p><b>风险分 {score} / 等级 {level}</b>　（本机采集，数据不出这台电脑）</p>'
                f'<ul style="margin-top:2px">{items}</ul>'
                f'<p><b>建议：</b>{advice}</p>')
            self.b_close2.setText('我知道了')
            self.b_explain.setText('让 Doro 解释')
        else:
            self.head.setText('⚠ Doro 发现高风险页面！')
            self.url.setText(f"页面：{data.get('url', '')}")
            items = ''.join(f'<li>{escape(str(f2.get("detail", "")))}（+{f2.get("weight", 0)}）</li>'
                            for f2 in data.get('findings', [])[:8])
            self.detail.setHtml(
                f'<p><b>风险分 {score} / 等级 {level}</b></p><ul style="margin-top:2px">{items}</ul>')
            self.b_close2.setText('我知道了，别访问了')
            self.b_explain.setText('让 Doro 解释')
        self.show(); self.raise_(); self.activateWindow()
        self.pet.place_alert()          # 出现在 Doro 旁边并跟随
        self.pet.set_alert(True)

    def mark_false_positive(self):
        """用户点「误报，静默」：把当前这条规则的同类告警静默掉。"""
        d = self.data or {}
        if d.get('kind') != 'sys':
            return
        self.pet.mark_false_positive(d)
        self.close_card()

    def close_card(self):
        self.close(); self.pet.set_alert(False)

    def apply_scale(self):
        """设置里改了弹窗大小后即时生效"""
        self.frame.setFixedSize(*popup_size('alert'))
        if self.isVisible():
            self.pet.place_alert()

    def set_font(self, px):
        """跟随设置里的字号"""
        n = int(px)
        self.head.setStyleSheet(
            f"border:none;color:#C0392B;font-size:{n + 3}px;font-weight:bold;")
        self.url.setStyleSheet(
            f"border:none;color:#3C4655;font-size:{max(14, n - 2)}px;font-family:Consolas;")
        self.detail.setStyleSheet(
            "QTextBrowser{border:none;background:rgba(255,255,255,220);border-radius:8px;"
            f"font-size:{n}px;color:#3C4655;padding:8px;}}")

    def explain(self):
        d = self.data or {}
        if d.get('kind') == 'sys':
            self.pet.last_sys_alert = dict(d)   # 后面说「这是误报」时知道指哪条
        findings = '；'.join(str(f2.get('detail', '')) for f2 in d.get('findings', [])[:6])
        if d.get('kind') == 'sys':
            q = (f"我电脑上的主机安全监控刚报了一条异常：{d.get('title','')}，"
                 f"对象是 {d.get('subject','')}，依据：{findings}。"
                 f"请用大白话解释这可能意味着什么、我该怎么排查，别夸大风险。")
        else:
            q = (f"浏览器的防护插件刚拦截了一个风险页面：{d.get('url','')}，风险分 {d.get('score','')}，"
                 f"检测到：{findings}。请用大白话告诉我：这个页面想干什么？我该怎么办？")
        bubble = self.pet.bubble
        if not llm_client.configured(CFG):
            # 没 API 时屏蔽对话：不开聊天窗，托盘气泡说明，告警卡本身照常显示
            self.pet._hint_no_api()
            return
        bubble.popup()
        if d.get('kind') == 'sys':
            bubble.append_status(
                '💡 如果结论是误报，回我一句「这是误报」，我就把这类提醒静默；'
                '其他异常照常报。想恢复就说「恢复告警」。')
        bubble.history.append({'role': 'user', 'content': q})
        bubble.view.append(f'<p style="color:#2E6E8E"><b>我：</b>{q}</p>')
        cur = bubble.view.textCursor()
        bubble._pending_pos = cur.position()
        bubble.view.append('<p style="color:#999">Doro 分析中…</p>')
        threading.Thread(target=bubble._ask_from,
                         args=(list(bubble.history[-12:]),), daemon=True).start()
        self.close_card()

# ---------------- 站点学习：拖拽分析卡 / 轻量小窗 ----------------
class SiteBridge(QObject):
    analyzed = pyqtSignal(dict)


SITE_BRIDGE = SiteBridge()

RISK_BADGE = {
    'high':    ('高风险', '#C0392B'),
    'medium':  ('需留意', '#B9770E'),
    'low':     ('低风险', '#1F7A6B'),
    'unknown': ('无法识别', '#5D6D7E'),
}


def _place_near_pet(win, pet, pad=14):
    """把弹窗贴在桌宠左/右侧，并夹进屏幕可见范围"""
    scr = QApplication.desktop().availableGeometry(win)
    g = pet.geometry()
    w, h = win.width(), win.height()
    x = g.right() + pad
    if x + w > scr.right() - 8:
        x = g.left() - w - pad
    x = max(scr.left() + 8, min(x, scr.right() - w - 8))
    y = max(scr.top() + 8, min(g.center().y() - h // 2, scr.bottom() - h - 8))
    win.move(x, y)


class MiniHint(QWidget):
    """选过「继续访问」的站点，后续告警只弹这个轻量小窗。
    不抢焦点、不播语音、不切警示脸，5 秒自动消失。"""
    def __init__(self, pet):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.pet = pet
        self.frame = rounded_frame(372, 96, bg=(255, 255, 255, 240), border=(46, 139, 139))
        f = self.frame
        lay = QVBoxLayout(f); lay.setContentsMargins(14, 10, 14, 10); lay.setSpacing(3)
        self.title = QLabel('🔎 已按你的选择继续访问')
        self.title.setStyleSheet('border:none;color:#1F7A6B;font-size:14px;font-weight:bold;')
        lay.addWidget(self.title)
        self.sub = QLabel('')
        self.sub.setWordWrap(True)
        self.sub.setStyleSheet('border:none;color:#3C4655;font-size:12px;')
        lay.addWidget(self.sub, 1)
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(f)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.close)

    def show_hint(self, data, entry):
        host = site_learning.host_of(data.get('url', '')) or '该站点'
        score = data.get('score', '?')
        hits = int((entry or {}).get('hits', 0) or 0)
        self.sub.setText(
            f'{host} · 本次仍检测到风险 {score} 分\n'
            f'已记住你的选择，改用小窗提示（第 {hits} 次）· 可在设置里改回完整告警')
        self.show(); self.raise_()
        _place_near_pet(self, self.pet, pad=12)
        self.timer.start(5000)


class SiteCard(QWidget):
    """把网址拖给 Doro 后弹出的分析卡：风险、依据来源、以及用户选择。"""
    def __init__(self, pet):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.pet = pet
        self.result = None
        self.frame = rounded_frame(*popup_size('site'), bg=(246, 250, 255, 246),
                                   border=(46, 139, 139))
        f = self.frame
        lay = QVBoxLayout(f); lay.setContentsMargins(16, 14, 16, 12); lay.setSpacing(7)
        head = QLabel('🔎 Doro 站点分析')
        head.setStyleSheet('border:none;color:#142A4E;font-size:18px;font-weight:bold;')
        lay.addWidget(head)
        self.url = QLabel(''); self.url.setWordWrap(True)
        self.url.setStyleSheet('border:none;color:#3C4655;font-size:12px;font-family:Consolas;')
        lay.addWidget(self.url)
        self.badge = QLabel('分析中…')
        self.badge.setStyleSheet('border:none;color:#5D6D7E;font-size:14px;font-weight:bold;')
        lay.addWidget(self.badge)
        self.detail = QTextBrowser()
        self.detail.setStyleSheet(
            'QTextBrowser{border:none;background:rgba(255,255,255,225);border-radius:10px;'
            'font-size:13px;color:#3C4655;padding:9px;}')
        lay.addWidget(self.detail, 1)
        self.cb_open = QCheckBox('同时用浏览器打开这个网址（默认不打开）')
        self.cb_open.setStyleSheet('border:none;color:#3C4655;font-size:12px;')
        lay.addWidget(self.cb_open)
        row = QHBoxLayout(); row.setSpacing(8)
        b1 = QPushButton('✅ 继续访问')
        b1.setStyleSheet('QPushButton{background:#1F7A6B;color:white;border:none;'
                         'border-radius:10px;padding:9px 10px;font-size:13px;font-weight:bold;}'
                         'QPushButton:hover{background:#2E8B8B;}')
        b1.clicked.connect(lambda: self._decide('continue'))
        b2 = QPushButton('🚫 不再访问')
        b2.setStyleSheet('QPushButton{background:#C0392B;color:white;border:none;'
                         'border-radius:10px;padding:9px 10px;font-size:13px;font-weight:bold;}'
                         'QPushButton:hover{background:#96281B;}')
        b2.clicked.connect(lambda: self._decide('avoid'))
        b3 = QPushButton('✕ 关闭')
        b3.setStyleSheet('QPushButton{background:#8595AA;color:white;border:none;'
                         'border-radius:10px;padding:9px 10px;font-size:13px;}'
                         'QPushButton:hover{background:#6C7A89;}')
        b3.clicked.connect(self.close)
        for b in (b1, b2, b3):
            row.addWidget(b)
        lay.addLayout(row)
        self.hint = QLabel('选「继续访问」后，这个域名以后只弹小窗提示，不再弹完整告警卡。')
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet('border:none;color:#8595AA;font-size:11px;')
        lay.addWidget(self.hint)
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(f)
        SITE_BRIDGE.analyzed.connect(self._on_result)

    def analyze(self, raw):
        u = site_learning.extract_url(raw)
        self.result = None
        self.cb_open.setChecked(False)
        self.url.setText('网址：' + (u or '（没识别到网址）'))
        self.badge.setText('分析中…')
        self.badge.setStyleSheet('border:none;color:#5D6D7E;font-size:14px;font-weight:bold;')
        self.detail.setHtml('<p>Doro 正在看这个网址…</p>')
        self.show(); self.raise_()
        _place_near_pet(self, self.pet)

        def work():
            try:
                r = site_learning.analyze_site(CFG, raw)
            except Exception as e:
                r = site_learning.local_rules(raw)
                r['error'] = str(e)
            SITE_BRIDGE.analyzed.emit(r)

        threading.Thread(target=work, daemon=True).start()

    def _on_result(self, r):
        self.result = r
        u = r.get('url') or ''
        self.url.setText('网址：' + (u or '（没识别到网址）'))
        lv = r.get('risk', 'unknown')
        name, color = RISK_BADGE.get(lv, RISK_BADGE['unknown'])
        label = r.get('label', '')
        src = 'AI 分析' if r.get('source') == 'llm' else '本地规则'
        if r.get('llm_failed'):
            src += '（AI 调用失败，已回落本地）'
        self.badge.setText(f'{name} · {label}　｜　依据：{src}')
        self.badge.setStyleSheet(f'border:none;color:{color};font-size:14px;font-weight:bold;')
        reasons = ''.join(f'<li>{x}</li>' for x in r.get('reasons', []))
        advice = r.get('advice', '')
        self.detail.setHtml(
            f'<p><b>判断理由</b></p><ul style="margin-top:2px">{reasons}</ul>'
            f'<p><b>建议：</b>{advice}</p>'
            '<p style="color:#8595AA;font-size:11px">仅依据网址字符串判断，Doro 没有打开或下载这个页面；'
            '未配置模型服务时为本地规则结果。</p>')
        self.hint.setText(
            '选「继续访问」后，这个域名以后只弹小窗提示，不再弹完整告警卡。'
            if u else '没识别到网址：请拖浏览器地址栏的链接，或复制网址后用托盘菜单分析。')

    def apply_scale(self):
        self.frame.setFixedSize(*popup_size('site'))
        if self.isVisible():
            _place_near_pet(self, self.pet)

    def _decide(self, decision):
        r = self.result or {}
        u = r.get('url') or ''
        if u:
            site_learning.remember(CFG, u, decision, r)
        if decision == 'continue' and self.cb_open.isChecked() and u:
            try:
                QDesktopServices.openUrl(QUrl(u))
            except Exception:
                pass
        self.close()
        try:
            host = site_learning.host_of(u)
            msg = (f'{host} 以后只弹小窗提示，不再弹完整告警卡。'
                   if decision == 'continue' else
                   f'{host} 以后仍会弹出完整风险告警。') if u else '没识别到网址，本次没有记录。'
            self.pet.tray.showMessage('Doro 记住了 🧠' if u else '没记住',
                                      msg, QSystemTrayIcon.Information, 3500)
        except Exception:
            pass


# ---------------- 桌面智能体：受限任务执行（v2.6） ----------------
class TaskBridge(QObject):
    """后台线程（意图解析 / 工具执行）→ 主线程渲染，避免卡住桌宠动画。"""
    planReady = pyqtSignal(object)      # dict 或 None
    resultReady = pyqtSignal(object)     # dict
    openSettings = pyqtSignal(int)


class TaskCard(QWidget):
    """「让 Doro 做事」：自然语言 → 白名单工具 → 危险动作二次确认 → 结构化结果。

    参考 UFO² 的 API 执行（不模拟键鼠）、BANDORI 的手动授权、
    Open Interpreter 的 approvals。本地规则解析优先，**不依赖大模型 API**；
    配了 API 时才让模型辅助理解更难的说法。
    """
    def __init__(self, pet):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.pet = pet
        self.plan = None
        self.busy = False
        # 每张任务卡用自己的桥，避免多实例之间信号串台
        self.bridge = TaskBridge()
        self.frame = rounded_frame(*popup_size('task'),
                                   bg=(245, 248, 255, 248), border=(74, 110, 190))
        f = self.frame
        lay = QVBoxLayout(f); lay.setContentsMargins(16, 14, 16, 12); lay.setSpacing(7)

        headrow = QHBoxLayout()
        head = QLabel('🤖 让 Doro 做事')
        head.setStyleSheet('border:none;color:#1E3A6E;font-size:18px;font-weight:bold;')
        headrow.addWidget(head); headrow.addStretch(1)
        b_close = QPushButton('×')
        b_close.setFixedSize(32, 30)
        b_close.setStyleSheet(
            'QPushButton{background:transparent;border:none;color:#8FA0BC;font-size:22px;'
            'font-weight:bold;}QPushButton:hover{color:#C0392B;}')
        b_close.clicked.connect(self.hide)
        headrow.addWidget(b_close)
        lay.addLayout(headrow)

        self.status = QLabel('说一句要我做的事，我会先说清楚打算怎么做，危险动作会先问你。')
        self.status.setWordWrap(True)
        self.status.setStyleSheet('border:none;color:#4A5B78;font-size:12px;')
        lay.addWidget(self.status)

        self.detail = QTextBrowser()
        self.detail.setOpenExternalLinks(False)
        self.detail.setStyleSheet(
            'QTextBrowser{border:none;background:rgba(255,255,255,225);border-radius:10px;'
            'font-size:13px;color:#3C4655;padding:10px;}')
        lay.addWidget(self.detail, 1)

        # 动作类工具的二次确认区（默认隐藏）
        self.confirm_bar = QWidget()
        crow = QHBoxLayout(self.confirm_bar)
        crow.setContentsMargins(0, 2, 0, 0); crow.setSpacing(8)
        self.b_confirm = QPushButton('✅ 确认执行')
        self.b_confirm.setStyleSheet(
            'QPushButton{background:#E8912D;color:white;border:none;border-radius:10px;'
            'padding:9px 14px;font-size:13px;font-weight:bold;}'
            'QPushButton:hover{background:#C06A1F;}')
        self.b_confirm.clicked.connect(self._confirm)
        self.b_cancel = QPushButton('取消')
        self.b_cancel.setStyleSheet(
            'QPushButton{background:#8595AA;color:white;border:none;border-radius:10px;'
            'padding:9px 14px;font-size:13px;}QPushButton:hover{background:#6C7A89;}')
        self.b_cancel.clicked.connect(self._cancel)
        crow.addWidget(self.b_cancel); crow.addWidget(self.b_confirm)
        self.confirm_bar.hide()
        lay.addWidget(self.confirm_bar)

        # 示例指令（点一下直接填进输入框，方便课堂演示）
        ex = QHBoxLayout(); ex.setSpacing(6)
        for label, text in (('体检', '帮我体检一下'), ('看告警', '看看最近的告警'),
                            ('高占用', '看看 CPU 占用最高的进程'), ('能做什么', '你能做什么')):
            b = QPushButton(label)
            b.setStyleSheet(
                'QPushButton{background:#E8EFFB;color:#2C4B7C;border:none;border-radius:8px;'
                'padding:5px 9px;font-size:12px;}QPushButton:hover{background:#D2E0F7;}')
            b.clicked.connect(lambda _, t=text: self._preset(t))
            ex.addWidget(b)
        ex.addStretch(1)
        lay.addLayout(ex)

        row = QHBoxLayout(); row.setSpacing(8)
        self.input = QLineEdit()
        self.input.setPlaceholderText('例如：帮我体检一下 / 关闭主机监控 / 结束进程 12345')
        self.input.returnPressed.connect(self.submit)
        self.btn_send = QPushButton('执行')
        self.btn_send.setStyleSheet(
            'QPushButton{background:#4A6EC0;color:white;border:none;border-radius:10px;'
            'padding:9px 16px;font-size:13px;font-weight:bold;}'
            'QPushButton:hover{background:#3A5AA6;}')
        self.btn_send.clicked.connect(self.submit)
        row.addWidget(self.input, 1); row.addWidget(self.btn_send)
        lay.addLayout(row)

        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(f)
        self.bridge.planReady.connect(self._on_plan)
        self.bridge.resultReady.connect(self._on_result)
        self._render_intro()

    # ---------- 渲染 ----------
    def _html(self, lines, color='#3C4655'):
        from html import escape
        body = ''.join(f'<p style="margin:2px 0">{escape(str(x))}</p>' for x in lines)
        self.detail.setHtml(f'<div style="color:{color}">{body}</div>')

    def _render_intro(self):
        self._html([
            '我可以替你做的事（都限制在本机，只读优先）：',
            '',
            '直接查：系统体检 / 高占用进程 / 近期告警 / 站点记忆 / 监控状态 / 网络连接 / 能力清单',
            '先确认：结束指定进程 / 开关监控 / 改站点访问决定 / 生成安全报告 / 打开设置页',
            '',
            '删文件、关机、改注册表、发消息、关防护、模拟键鼠、读密码等一律拒绝。',
            '危险动作会先弹这张卡让你点「确认执行」，模型说了也不算数。',
            '',
            '提示：这一层用本地规则解析，没配大模型 API 也能用。',
        ])

    def apply_scale(self):
        self.frame.setFixedSize(*popup_size('task'))
        if self.isVisible():
            _place_near_pet(self, self.pet)

    def set_font(self, px):
        n = max(11, int(px) - 5)
        self.detail.setStyleSheet(
            'QTextBrowser{border:none;background:rgba(255,255,255,225);border-radius:10px;'
            f'font-size:{n}px;color:#3C4655;padding:10px;}}')

    # ---------- 交互 ----------
    def popup(self, seed=None):
        self.show(); self.raise_()
        _place_near_pet(self, self.pet)
        self.input.setFocus()
        if seed:
            self._preset(seed)

    def _preset(self, text):
        self.input.setText(text)
        self.submit()

    def submit(self, text=None):
        t = (text if isinstance(text, str) else self.input.text()).strip()
        if not t or self.busy:
            return
        self.input.clear()
        self.plan = None
        self.confirm_bar.hide()
        self.busy = True
        self.btn_send.setEnabled(False)
        self.status.setText('正在理解你的指令…')
        self._html(['你说的：' + t, '', '正在匹配白名单工具（本地规则优先）…'])
        cfg = CFG
        planner = None
        if cfg.get('task_use_llm', True) and llm_client.configured(cfg):
            planner = lambda tt, mm: llm_client.task_plan(cfg, tt, mm)
        disabled = set(cfg.get('task_disabled_tools') or [])
        self.show(); self.raise_()
        _place_near_pet(self, self.pet)

        def work():
            try:
                p = task_agent.plan(t, cfg, planner, disabled)
            except Exception as e:
                p = {'tool': '__deny__', 'title': '解析失败', 'group': 'deny',
                     'need_confirm': False, 'confirmed': False, 'args': {}, '_text': t,
                     'reason': str(e)[:100],
                     'summary': '指令解析出错：' + str(e)[:80]}
            self.bridge.planReady.emit(p)

        threading.Thread(target=work, daemon=True).start()

    def _on_plan(self, p):
        self.busy = False
        self.btn_send.setEnabled(True)
        if p is None:
            self.status.setText('没识别成指令。可以说「你能做什么」看清单；闲聊请用聊天框。')
            self._html([
                '这句我没匹配到可执行工具，不会擅自做任何事。',
                '',
                '试试：帮我体检一下 / 看看最近的告警 / 关闭主机监控 / 生成一份安全报告',
                '或点上面的示例按钮，输入「你能做什么」看全部能力。',
            ], '#7A5B10')
            return
        self.plan = p
        if p.get('tool') == '__deny__':
            self.status.setText('已拦下：' + str(p.get('reason', '越权请求')))
            self._html([p.get('title', '这个我不能做'), '',
                        p.get('summary', ''),
                        '', 'Doro 只放行白名单里的安全工具，也不会替你模拟键鼠。'],
                       '#B03A2E')
            return
        if p.get('need_confirm'):
            args = p.get('args') or {}
            self.status.setText('这一步会改动设置或进程，请你确认后再执行。')
            self._html([
                '【待你确认】' + p.get('name', ''),
                '要做的事：' + p.get('desc', ''),
                '参数：' + (json.dumps(args, ensure_ascii=False) if args else '（无）'),
                '解析来源：' + ('本地规则' if p.get('source') == 'local' else '大模型辅助（仍受白名单约束）'),
                '风险级别：' + p.get('risk', ''),
                '',
                '原始指令：' + p.get('_text', ''),
                '', '点「确认执行」才真正动手；点「取消」什么都不做。',
            ], '#8A5A12')
            self.confirm_bar.show()
            return
        self.status.setText('已匹配工具，正在执行只读查询…')
        self._html(['执行：' + p.get('name', ''), '', '正在本机查询，结果稍后显示…'])
        self._run(p)

    def _cancel(self):
        self.confirm_bar.hide()
        self.plan = None
        self.status.setText('已取消，什么都没做。')
        self._html(['已取消这次动作，Doro 没有改动任何设置或进程。'], '#1F7A6B')

    def _confirm(self):
        p = self.plan
        if not p:
            return
        p['confirmed'] = True
        self.confirm_bar.hide()
        self.busy = True
        self.btn_send.setEnabled(False)
        self.status.setText('已确认，正在执行…')
        self._html(['执行：' + p.get('name', ''), '', '你已确认，正在本机执行…'])
        self._run(p)

    def _run(self, p):
        ctx = self.pet.task_ctx()

        def work():
            try:
                r = task_agent.execute(p, ctx)
            except Exception as e:
                r = {'ok': False, 'title': '执行出错', 'lines': [str(e)[:160]],
                     'level': 'warn', 'summary': '执行出错：' + str(e)[:80]}
            self.bridge.resultReady.emit(r)

        threading.Thread(target=work, daemon=True).start()

    def _on_result(self, r):
        self.busy = False
        self.btn_send.setEnabled(True)
        self.confirm_bar.hide()
        ok = bool(r.get('ok'))
        self.status.setText('完成 ✅' if ok else ('需要你确认' if r.get('need_confirm') else '未执行'))
        color = '#1F7A6B' if ok else ('#B03A2E' if r.get('blocked') else '#8A5A12')
        lines = [r.get('title', '结果')] + [''] + list(r.get('lines') or [])
        if ok:
            lines += ['', '结果仅来自本机，未上传任何数据。']
        self._html(lines, color)
        if r.get('_sync_guard'):
            try:
                self.pet._sync_guard_timer()
                if hasattr(self.pet, 'a_guard'):
                    self.pet.a_guard.blockSignals(True)   # 避免再触发 toggled 递归
                    self.pet.a_guard.setChecked(bool(CFG.get('sys_guard_enabled', True)))
                    self.pet.a_guard.blockSignals(False)
            except Exception:
                pass
        brief = str(r.get('summary', ''))[:90]
        try:
            self.pet.tray.showMessage('Doro 任务执行' if ok else 'Doro 已拦下',
                                      brief or r.get('title', ''),
                                      QSystemTrayIcon.Information if ok
                                      else QSystemTrayIcon.Warning, 4000)
        except Exception:
            pass
        if ok and not CFG.get('mute_all', False) and CFG.get('task_speak_result', False):
            try:
                self.pet.speaker.speak(brief or r.get('title', ''))
            except Exception:
                pass


# ---------------- 一键演示（v2.7）：只读展示卡 ----------------
class DemoCard(QWidget):
    """演示专用窗口：和真实告警卡/站点卡完全分开，没有任何决策按钮。

    不接 site_learning.remember / task_agent.execute，也不读真实 CFG 做判定；
    全部内容由 demo_mode.DemoSession 的沙箱步骤提供。
    """

    def __init__(self, pet):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.pet = pet
        self.step = None
        self.user_moved = False       # 用户拖过就尊重他的位置，不再自动贴回桌宠
        self._drag_off = None
        self.frame = rounded_frame(*popup_size('demo'), bg=(243, 249, 255, 247),
                                   border=(46, 139, 139))
        f = self.frame
        lay = QVBoxLayout(f); lay.setContentsMargins(16, 14, 16, 12); lay.setSpacing(7)
        self.head = QLabel('🎬 Doro 一键演示')
        self.head.setStyleSheet('border:none;color:#142A4E;font-size:18px;font-weight:bold;')
        lay.addWidget(self.head)
        self.effect = QLabel('')
        self.effect.setStyleSheet('border:none;color:#1F7A6B;font-size:13px;font-weight:bold;')
        lay.addWidget(self.effect)
        self.detail = QTextBrowser()
        self.detail.setStyleSheet(
            'QTextBrowser{border:none;background:rgba(255,255,255,225);border-radius:10px;'
            'font-size:14px;color:#3C4655;padding:10px;}')
        lay.addWidget(self.detail, 1)
        note = QLabel('演示会自己启动本地靶场并打开浏览器：每一幕都是真实页面、真实载荷、'
                      '真实告警卡。用「打开这一幕」重看页面，「上一幕 / 下一幕」控制进度。'
                      '按住标题或空白处拖动：桌宠、聊天框和这张卡会一起走（位置会记住）。')
        note.setWordWrap(True)
        note.setStyleSheet('border:none;color:#8595AA;font-size:11px;')
        lay.addWidget(note)
        row = QHBoxLayout(); row.setSpacing(8)
        self.b_open = QPushButton('🌐 打开这一幕')
        self.b_open.setStyleSheet(
            'QPushButton{background:#2E6E8E;color:white;border:none;border-radius:10px;'
            'padding:8px 12px;font-size:13px;}'
            'QPushButton:hover{background:#24566F;}'
            'QPushButton:disabled{background:#CFD5DE;color:#F5F7FA;}')
        self.b_open.clicked.connect(self.open_step)
        self.b_prev = QPushButton('⏮ 上一幕')
        self.b_prev.setStyleSheet(
            'QPushButton{background:#8595AA;color:white;border:none;border-radius:10px;'
            'padding:8px 14px;font-size:13px;}'
            'QPushButton:hover{background:#6C7A89;}'
            'QPushButton:disabled{background:#CFD5DE;color:#F5F7FA;}')
        self.b_prev.clicked.connect(self.prev_step)
        self.b_next = QPushButton('⏭ 下一幕')
        self.b_next.setStyleSheet(
            'QPushButton{background:#1F7A6B;color:white;border:none;border-radius:10px;'
            'padding:8px 14px;font-size:13px;font-weight:bold;}'
            'QPushButton:hover{background:#2E8B8B;}')
        self.b_next.clicked.connect(self.next_step)
        self.b_stop = QPushButton('⏹ 结束演示')
        self.b_stop.setStyleSheet(
            'QPushButton{background:#8595AA;color:white;border:none;border-radius:10px;'
            'padding:8px 14px;font-size:13px;}'
            'QPushButton:hover{background:#6C7A89;}')
        self.b_stop.clicked.connect(self.stop)
        row.addStretch(1)
        row.addWidget(self.b_open)
        row.addWidget(self.b_prev); row.addWidget(self.b_next); row.addWidget(self.b_stop)
        lay.addLayout(row)
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(f)
        # 拖动：标题、副标题、卡片空白处都能拖（正文区留给滚动/选择，按钮留给点击）
        for w in (f, self.head, self.effect, note):
            w.setCursor(Qt.SizeAllCursor)
            w.installEventFilter(self)

    # ---- 拖动与位置记忆 ----
    def _on_press(self, e):
        if e.button() == Qt.LeftButton:
            self._drag_off = e.globalPos() - self.frameGeometry().topLeft()
            # 三者联动：拖演示卡时，桌宠与聊天框按同一位移一起走
            self.pet.begin_group_drag(e.globalPos())
            self.pet.dragging = True
            e.accept()

    def _on_move(self, e):
        if self._drag_off is not None and (e.buttons() & Qt.LeftButton):
            self.pet.update_group_drag(e.globalPos())
            self.user_moved = True
            e.accept()

    def _on_release(self, e):
        if self._drag_off is not None:
            self._drag_off = None
            self.pet.end_group_drag()
            self.pet.dragging = False
            self.remember_pos()
            e.accept()

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QEvent.MouseButtonPress:
            self._on_press(ev)
        elif t == QEvent.MouseMove:
            self._on_move(ev)
        elif t == QEvent.MouseButtonRelease:
            self._on_release(ev)
        return False          # 不吞事件：标签/框架本身没有交互逻辑

    def remember_pos(self):
        """拖完记住位置，下次演示直接摆回这里。"""
        try:
            CFG['demo_pos'] = [int(self.x()), int(self.y())]
            cm.save_config(CFG)
        except Exception:
            pass

    def apply_saved_pos(self):
        """有记忆位置就摆回去；返回是否摆过。"""
        pos = CFG.get('demo_pos')
        if not (isinstance(pos, (list, tuple)) and len(pos) == 2):
            return False
        try:
            scr = QApplication.desktop().availableGeometry(self)
            x = max(scr.left() + 8, min(int(pos[0]), scr.right() - self.width() - 8))
            y = max(scr.top() + 8, min(int(pos[1]), scr.bottom() - self.height() - 8))
            self.move(x, y)
            self.user_moved = True
            return True
        except Exception:
            return False

    def hint(self, text):
        self.effect.setText(str(text))

    def show_step(self, step):
        """渲染一幕；step 来自 demo_mode，UI 不参与任何判定。"""
        self.step = step or {}
        no, total = int(self.step.get('no', 1)), int(self.step.get('total', 1))
        self.head.setText('🎬 %s · 第 %d/%d 幕' % (
            self.step.get('tag', '一键演示'), no, total))
        score = self.step.get('score')
        expect = self.step.get('expect')
        if score is None:
            self.effect.setText('真实告警链路：本地规则打分 → 127.0.0.1:18777 → 桌宠告警卡')
        elif expect is not None and score != expect:
            self.effect.setText('实测 %s 分（规则基线 %s 分）' % (score, expect))
        else:
            self.effect.setText('实测规则得分 %s 分 · 与插件同一套权重' % score)
        self.detail.setHtml(self.step.get('html', ''))
        self.b_prev.setEnabled(no > 1)
        self.b_open.setEnabled(bool(self.step.get('url')))
        self.b_next.setText('⏭ 下一幕' if no < total else '✓ 完成')
        was_visible = self.isVisible()
        self.show(); self.raise_()
        # 只在第一次出现时定位：拖过就保持用户位置，翻幕也不再跳来跳去
        if not self.user_moved and not was_visible:
            if not self.apply_saved_pos():
                _place_near_pet(self, self.pet)

    def open_step(self):
        idx = 0
        try:
            idx = int(getattr(self.pet, 'demo_step_idx', 0) or 0)
            self.pet.demo_open(idx)
        except Exception:
            pass

    def next_step(self):
        # 推进失败只提示，不结束演示：演示只能由用户显式「结束演示」收尾
        try:
            self.pet.demo_next()
        except Exception as e:
            self.pet._log_demo('DemoCard.next_step', str(e)[:200])
            self.hint('⚠ 这一幕没能推进（%s），可以再点一次或点「结束演示」。' % str(e)[:40])

    def prev_step(self):
        try:
            self.pet.demo_previous()
        except Exception as e:
            self.pet._log_demo('DemoCard.prev_step', str(e)[:200])
            self.hint('⚠ 回看上一幕失败（%s），演示还在继续。' % str(e)[:40])

    def stop(self):
        self.pet.stop_demo()

    def apply_scale(self):
        self.frame.setFixedSize(*popup_size('demo'))
        if self.isVisible() and not self.user_moved:
            _place_near_pet(self, self.pet)

    def set_font(self, px):
        n = int(px)
        self.head.setStyleSheet(
            'border:none;color:#142A4E;font-size:%dpx;font-weight:bold;' % (n - 2))
        self.detail.setStyleSheet(
            'QTextBrowser{border:none;background:rgba(255,255,255,225);border-radius:10px;'
            'font-size:%dpx;color:#3C4655;padding:9px;}' % max(12, n - 6))

    def closeEvent(self, e):
        # 系统/焦点变化把窗口关掉时，只隐藏，不结束演示：
        # 演示只能由「结束演示」按钮、托盘项或最后一幕的「完成」收尾。
        try:
            self.pet._log_demo('DemoCard.closeEvent(intercepted)')
        except Exception:
            pass
        e.ignore()
        self.hide()


# ---------------- 桌宠本体 ----------------
class Pet(QWidget):
    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAcceptDrops(True)      # 接收从浏览器地址栏拖过来的网址

        # ---- 素材：全部原始帧，运行时按 scale 缩放 ----
        self.raw = {
            'normal': self._load_raw('doro_normal.png'),
            'alert': self._load_raw('doro_alert.png'),
            'listen': self._load_raw('doro_listen.png'),
            'talk': self._load_raw('doro_talk.png'),
            'run1': self._load_raw('doro_run1.png'),
            'run2': self._load_raw('doro_run2.png'),
            'peek_left': self._load_raw('doro_peek_left.png'),
            'peek_right': self._load_raw('doro_peek_right.png'),
        }
        self.normal = self.raw['normal']
        self.imgs = {}

        # ---- 外观 / 行为参数（托盘「设置」可改）----
        self.scale = float(CFG.get('pet_scale', 1.0) or 1.0)
        self.idle_run_sec = int(CFG.get('idle_run_sec', 45) or 0)
        self.enable_peek = bool(CFG.get('enable_peek', True))
        self.enable_tips = bool(CFG.get('enable_tips', True))
        self.last_active = time.time()   # 最后一次互动时间（闲置计时）

        self.alerting = False
        self.settings_dialog = None   # 设置中心（非模态，避免挡住告警卡按钮）
        self.l2d = None               # Live2D 画布（None = 内置像素形象）
        self.mode = 'normal'          # normal / alert / listen / talk / run / peek
        self.hover = False            # 鼠标是否悬停（悬停时停止浮动）
        self.dragging = False
        self.phase = 0
        self.face = 1                 # 朝向：1 向右，-1 向左
        self.run_target = None
        self.run_ticks = 0
        self.run_hops = 0
        self.peek_side = None         # 'left' / 'right'
        self.anim = None
        # 吸附/趴边动画或拖动期间冻结聊天框自动摆位，避免和动画抢位置导致边缘抽搐
        self._freeze_bubble = False

        self.apply_scale()
        scr = QApplication.desktop().availableGeometry()
        self.base_y = scr.bottom() - self.height() - 60
        self._group_drag = None          # 三窗口联动拖动的位移快照
        pos = CFG.get('pet_pos')
        if isinstance(pos, (list, tuple)) and len(pos) == 2:
            try:
                x = max(scr.left() + 8, min(int(pos[0]), scr.right() - self.width() - 8))
                y = max(scr.top() + 8, min(int(pos[1]), scr.bottom() - self.height() - 8))
                self.base_y = y
                self.move(x, y)
            except Exception:
                self.move(scr.left() + 200, self.base_y)
        else:
            self.move(scr.left() + 200, self.base_y)
        self.bubble = ChatBubble(self)
        self.alert_card = AlertCard(self)
        self.site_card = SiteCard(self)
        self.mini_hint = MiniHint(self)
        self.task_card = TaskCard(self)      # 「让 Doro 做事」白名单工具卡
        self.demo_card = DemoCard(self)      # 一键演示卡：只读，不复用真实决策按钮
        self.file_card = file_ui.FileCard(self)   # 拖文件给 Doro 后的体检卡
        self.file_hub = None                     # 文件管家面板（第一次打开才建）
        self.memo_timer = QTimer(self)           # 到点备忘提醒
        self.memo_timer.timeout.connect(self.check_memos)
        self.memo_timer.start(30 * 1000)
        self.demo = None                     # 当前演示会话（None = 没在演示）
        self.demo_site = None                # 演示用的本地靶场 HTTP 服务
        self.demo_prev = None                # 演示前的弹窗 / 监控 / 形象状态
        self.demo_timer = QTimer(self)
        self.demo_timer.setSingleShot(True)
        self.demo_timer.timeout.connect(self.demo_next)
        self.a_demo = None
        self.a_update = None
        self._upd_thread = None              # 更新检查 / 下载后台线程
        self._proactive_state = {}           # 主动搭话的连续次数 / 上次时间
        self.last_sys_alert = None           # 最近一条主机告警，供「这是误报」定位
        self.task_card.bridge.openSettings.connect(
            lambda t: self.open_settings(tab=int(t)))

        # ---- 语音输入 / 输出 ----
        self.speaker = Speaker()
        self.speaker.playReady.connect(self.on_speak_file)
        self.voice = VoiceInput(CFG.get('mic_device'))
        self.voice.silence_seconds = float(CFG.get('vad_silence', 1.2))
        self.voice.max_seconds = int(CFG.get('voice_max_sec', 30))
        self.voice.status.connect(self._voice_status)
        self.voice.finished.connect(self.on_voice_text)
        self.voice.level.connect(self.bubble._on_voice_level)
        self.voice.elapsed.connect(self.bubble._on_voice_elapsed)
        self.voice.state.connect(self.bubble._on_voice_state)
        if HAS_QTMEDIA:
            self.player = QMediaPlayer()
            self.player.mediaStatusChanged.connect(self.on_media_status)
        # 模型自带语音用独立播放器，避免和 TTS 播报抢同一个 QMediaPlayer
        self.model_voice = live2d_audio.ModelVoice()
        self.model_voice.set_volume(float(CFG.get('live2d_voice_volume', 0.7) or 0.7))

        t = QTimer(self); t.timeout.connect(self.tick); t.start(60)
        self.tip_timer = QTimer(self); self.tip_timer.timeout.connect(self.idle_tip)
        self.tip_timer.start(5 * 60 * 1000)
        # 没配 API 时每天托盘提醒一次（可在设置里关）；
        # 启动 90 秒后查第一次，之后每 30 分钟查一次（跨天即可再提醒）
        self.api_remind_timer = QTimer(self)
        self.api_remind_timer.timeout.connect(self._maybe_remind_api)
        self.api_remind_timer.start(30 * 60 * 1000)
        QTimer.singleShot(90 * 1000, self._maybe_remind_api)

        # ---- 主机安全监控（v2.5）：进程 / CPU / 流量异常，后台线程采集 ----
        self.guard = sys_guard.Guard(CFG)
        self._guard_busy = False
        SYS_BRIDGE.finding.connect(self.on_sys_alert)
        SYS_BRIDGE.proactive.connect(self.on_proactive)
        self.guard_timer = QTimer(self)
        self.guard_timer.timeout.connect(self._guard_tick)
        self._sync_guard_timer()

        # ---- 增强包（v2.9.9）：剪贴板 / 下载即体检 / 磁盘预警 / 主动提醒 / 定时任务 ----
        self._plus_last_run = {}
        self.plus_timer = QTimer(self)
        self.plus_timer.timeout.connect(self._plus_tick)
        self.plus_timer.start(3 * 1000)
        self.plus_slow_timer = QTimer(self)
        self.plus_slow_timer.timeout.connect(self._plus_slow_tick)
        self.plus_slow_timer.start(10 * 60 * 1000)
        QTimer.singleShot(20 * 1000, self._plus_slow_tick)

        tray = QSystemTrayIcon(QIcon(self.normal.scaled(64, 64, Qt.KeepAspectRatio,
                                                        Qt.SmoothTransformation)))
        menu = QMenu()
        # 菜单瘦身：原来 28 项 + 5 条分隔线 = 33 行，实测高 1100px 以上，
        # 在 1080p 屏上比可用高度还高、根本显示不全。现在一级只留高频项，
        # 其余收进 4 个子菜单；「一键演示」仍排第一项（老师右键第一项就能看）。
        self.a_demo = QAction(demo_mode.DEMO_MENU_LABEL, menu,
                              triggered=self.toggle_demo)
        menu.addAction(self.a_demo)
        menu.addSeparator()
        menu.addAction(QAction('💬 打开聊天框', menu, triggered=self.open_chat))
        menu.addAction(QAction('🎤 语音输入', menu, triggered=self.start_voice))
        menu.addAction(QAction('🤖 让 Doro 做事…', menu, triggered=self.open_task))
        menu.addAction(QAction('✨ 新功能面板…', menu, triggered=self.open_plus_panel))

        m_file = menu.addMenu('📁 文件管家')
        m_file.addAction(QAction('🔍 找文件…', m_file,
                                 triggered=lambda: self.open_file_hub('search')))
        m_file.addAction(QAction('🧹 清理…', m_file,
                                 triggered=lambda: self.open_file_hub('clean')))
        m_file.addAction(QAction('🏷 标注…', m_file,
                                 triggered=lambda: self.open_file_hub('tags')))
        m_file.addAction(QAction('📝 备忘录…', m_file,
                                 triggered=lambda: self.open_file_hub('memo')))
        m_file.addSeparator()
        m_file.addAction(QAction('🩺 选文件让 Doro 体检…', m_file,
                                 triggered=self.pick_files_to_inspect))

        m_sec = menu.addMenu('🛡 安全')
        m_sec.addAction(QAction('📊 立即体检一次', m_sec,
                                triggered=self.check_system_now))
        m_sec.addAction(QAction('🚫 误报静默 / 恢复告警…', m_sec,
                                triggered=self.show_suppressions))
        m_sec.addAction(QAction('📋 生成安全报告', m_sec,
                                triggered=lambda: self.run_command('生成一份安全报告')))
        m_sec.addSeparator()
        m_sec.addAction(QAction('🔗 拖入 / 粘贴网址，让 Doro 分析', m_sec,
                                triggered=self.analyze_from_clipboard))
        m_sec.addAction(QAction('🧠 站点学习记录…', m_sec,
                                triggered=lambda: self.open_settings(tab=8)))
        m_sec.addAction(QAction('⚙ 主机监控设置…', m_sec,
                                triggered=lambda: self.open_settings(tab=9)))
        self.a_guard = QAction('🛡 主机安全监控（进程 / CPU / 流量）', m_sec,
                               checkable=True)
        self.a_guard.setChecked(bool(CFG.get('sys_guard_enabled', True)))
        self.a_guard.toggled.connect(self.set_guard_enabled)
        m_sec.addAction(self.a_guard)

        m_demo = menu.addMenu('🎭 演示小动作')
        m_demo.addAction(QAction('💬 演示主动搭话', m_demo,
                                 triggered=self.demo_proactive))
        m_demo.addAction(QAction('🚨 演示一条主机告警', m_demo,
                                 triggered=self.demo_sys_alert))
        m_demo.addAction(QAction('🏃 跑一圈', m_demo, triggered=self.demo_run))
        m_demo.addAction(QAction('👀 去屏幕边趴着', m_demo, triggered=self.demo_peek))

        self.a_mute = QAction('🔇 一键禁音', menu, checkable=True)
        self.a_mute.setChecked(bool(CFG.get('mute_all', False)))
        self.a_mute.toggled.connect(self.set_muted)
        menu.addAction(self.a_mute)
        menu.addAction(QAction('⚙ 设置中心…', menu, triggered=self.open_settings))

        m_more = menu.addMenu('🔧 更多')
        m_more.addAction(QAction('🛒 插件市场…', m_more,
                                 triggered=lambda: self.open_settings(tab=2)))
        m_more.addAction(QAction('🎨 切换桌宠形象', m_more,
                                 triggered=lambda: self.open_settings(tab=1)))
        m_more.addAction(QAction('🩺 环境自检与修复', m_more,
                                 triggered=lambda: self.open_settings(tab=6)))
        self.a_update = QAction('🔄 检查更新…', m_more, triggered=self.check_update)
        m_more.addAction(self.a_update)
        m_more.addSeparator()
        m_more.addAction(QAction('🗑 卸载…', m_more, triggered=self.open_uninstall))

        menu.addSeparator()
        menu.addAction(QAction('👁 显示 / 隐藏 Doro', menu, triggered=self.toggle_visible))
        menu.addAction(QAction('退出', menu, triggered=QApplication.quit))
        tray.setContextMenu(menu); tray.show(); self.tray = tray
        # 启动时应用一键禁音状态（持久化在配置里）
        self.speaker.enabled = not bool(CFG.get('mute_all', False))
        BRIDGE.alertReceived.connect(self.on_alert)
        self.apply_appearance()

    def _load_raw(self, name):
        path = os.path.join(ASSETS, name)
        pm = QPixmap(path)
        return pm if not pm.isNull() else QPixmap(os.path.join(ASSETS, 'doro_normal.png'))

    def _load_sprite(self, name):
        return self._load_raw(name)

    def apply_scale(self):
        """按 scale 重算所有帧，并把窗口设为最大帧尺寸（透明边不挡鼠标）"""
        s = max(0.5, min(2.0, float(self.scale)))
        self.scale = s
        self.imgs = {}
        max_w = max_h = 1
        for k, pm in self.raw.items():
            if pm.isNull():
                continue
            w, h = max(1, int(pm.width() * s)), max(1, int(pm.height() * s))
            self.imgs[k] = pm.scaled(w, h, Qt.IgnoreAspectRatio, Qt.FastTransformation)
            max_w, max_h = max(max_w, w), max(max_h, h)
        self.setFixedSize(max_w, max_h)
        self.update()

    def apply_settings(self):
        """从 CFG 重新应用设置（即时生效）"""
        self.speaker.enabled = not bool(CFG.get('mute_all', False))
        self.model_voice.set_volume(float(CFG.get('live2d_voice_volume', 0.7) or 0.7))
        if not bool(CFG.get('live2d_voice', True)):
            self.model_voice.stop()
        self.scale = float(CFG.get('pet_scale', 1.0) or 1.0)
        self.idle_run_sec = int(CFG.get('idle_run_sec', 45) or 0)
        self.enable_peek = bool(CFG.get('enable_peek', True))
        self.enable_tips = bool(CFG.get('enable_tips', True))
        self.voice.mic_hint = CFG.get('mic_device')
        self.voice.silence_seconds = float(CFG.get('vad_silence', 1.2) or 1.2)
        self.voice.max_seconds = int(CFG.get('voice_max_sec', 30) or 30)
        if self.l2d is not None and hasattr(self.l2d, 'set_fps'):
            self.l2d.set_fps(int(CFG.get('live2d_fps', 30)))
        if not self.enable_peek:
            self.exit_peek()
        self.apply_appearance()
        self.bubble.set_font(int(CFG.get('chat_font', 20) or 20))
        self.alert_card.set_font(int(CFG.get('chat_font', 20) or 20))
        self.bubble.apply_scale()          # 「弹窗大小」设置即时生效
        self.alert_card.apply_scale()
        self.site_card.apply_scale()
        self.file_card.apply_scale(float(CFG.get('bubble_scale', 1.0) or 1.0))
        self.task_card.apply_scale()
        if getattr(self, 'demo_card', None) is not None:
            self.demo_card.apply_scale()
        self.task_card.set_font(int(CFG.get('chat_font', 20) or 20))
        if getattr(self, 'demo_card', None) is not None:
            self.demo_card.set_font(int(CFG.get('chat_font', 20) or 20))
        self.update()
        # 设置里改了监控阈值 / 采样间隔后即时生效
        self.guard.reload(CFG)
        self._sync_guard_timer()

    # ---------- 主机安全监控（v2.5） ----------
    def _sync_guard_timer(self):
        """按配置启停轮询；psutil 缺失时只提示一次，不影响桌宠其他功能。"""
        on = bool(CFG.get('sys_guard_enabled', True)) and sys_guard.available()
        if on:
            ms = max(2, min(60, int(CFG.get('sys_interval_sec', 5) or 5))) * 1000
            self.guard_timer.start(ms)
        else:
            self.guard_timer.stop()
        if hasattr(self, 'a_guard') and self.a_guard.isChecked() != on:
            self.a_guard.setChecked(on)

    def _guard_tick(self):
        """采集放后台线程：遍历进程表可能几十~几百毫秒，绝不能卡住桌宠动画"""
        if self._guard_busy or not bool(CFG.get('sys_guard_enabled', True)):
            return
        if not sys_guard.available():
            self.guard_timer.stop()
            return
        self._guard_busy = True

        def work():
            try:
                for a in self.guard.poll():
                    SYS_BRIDGE.finding.emit(a)
                # 复用这一轮采集的快照做主动搭话判定（不额外遍历进程表）
                self._proactive_tick(getattr(self.guard, 'last_snap', None))
            except Exception as e:
                SYS_BRIDGE.finding.emit({
                    'kind': 'sys', 'rule': 'error', 'title': '监控采集失败',
                    'subject': '主机安全监控', 'score': 0, 'level': 'low',
                    'findings': [{'detail': str(e)[:120], 'weight': 0}],
                    'time': time.strftime('%Y-%m-%d %H:%M:%S'),
                    'advice': '可在设置中心关闭监控，或检查 psutil 依赖。',
                    '_silent': True,
                })
            finally:
                self._guard_busy = False

        threading.Thread(target=work, daemon=True).start()

    def on_sys_alert(self, a):
        """主线程：弹卡 + 语音 + 系统托盘通知（每条都尊重一键禁音）"""
        self.last_active = time.time()
        if a.get('_silent'):
            return
        self.last_sys_alert = dict(a)
        if self.mode == 'peek':
            self.exit_peek()
        self.alert_card.show_alert(a)
        brief = sys_guard.format_brief(a)
        if bool(CFG.get('sys_notify_tray', True)):
            try:
                self.tray.showMessage('Doro 主机安全监控', brief,
                                      QSystemTrayIcon.Warning, 6000)
            except Exception:
                pass
        if bool(CFG.get('sys_notify_voice', True)) and self.speaker.enabled:
            try:
                self.speaker.speak(f'注意，{a.get("title", "发现异常")}，{a.get("subject", "")}')
            except Exception:
                pass

    def set_guard_enabled(self, on):
        CFG['sys_guard_enabled'] = bool(on)
        try:
            cm.save_config(CFG)
        except Exception:
            pass
        self.guard.reload(CFG)
        self._sync_guard_timer()
        try:
            self.tray.showMessage('Doro 主机安全监控',
                                  '已开启：进程 / CPU / 流量异常会主动提醒' if on
                                  else '已关闭：不再检测主机异常',
                                  QSystemTrayIcon.Information, 3500)
        except Exception:
            pass

    def check_system_now(self):
        """托盘「立即体检一次」：把当前系统状态用气泡报出来，不产生告警"""
        if not sys_guard.available():
            self.bubble.append_status('🛡 主机监控不可用：缺少 psutil 依赖。')
            return
        s = sys_guard.Guard(CFG).status()
        if not s.get('ok'):
            self.bubble.append_status('🛡 采集失败：' + str(s.get('error', ''))[:80])
            return
        top = s['top'][:3]
        top_txt = '、'.join(f'{n} {c}%' for n, c, _ in top) or '（无）'
        self.bubble.append_status(
            f'🛡 体检完成（{s["time"]}）：CPU {s["cpu"]}%（阈值 {s["cpu_limit"]:.0f}%），'
            f'进程 {s["proc_count"]} 个，占用最高：{top_txt}；'
            f'累计上行 {s["sent_mb"]} MB / 下行 {s["recv_mb"]} MB。')

    def mark_false_positive(self, a, reason='你标记这是误报'):
        """把同一类主机告警静默：对话说「这是误报」或告警卡按钮都走这里。"""
        a = a or getattr(self, 'last_sys_alert', None) or {}
        kind = a.get('rule') or 'cpu_high'
        if kind not in sys_guard.KIND_META:
            kind = 'cpu_high'
        row = sys_guard.suppress(CFG, kind, a.get('subject', ''), reason=reason)
        try:
            cm.save_config(CFG)
        except Exception:
            pass
        # 清掉这类告警的冷却时间戳：恢复后能立刻重新判，不被旧冷却挡住
        for key in [k for k in list(getattr(self.guard, 'last_alert', {})) if k[0] == kind]:
            self.guard.last_alert.pop(key, None)
        self.last_sys_alert = dict(a)
        msg = (f'🚫 已把「{row["label"]}」标记为误报，这类提醒不再重复弹；'
               '其他异常照常报。想恢复就说「恢复告警」。')
        self.bubble.append_status(msg)
        try:
            self.tray.showMessage('Doro 已记住这次误报', msg,
                                  QSystemTrayIcon.Information, 5000)
        except Exception:
            pass

    def show_suppressions(self):
        """托盘入口：查看当前静默项，并提醒恢复口令。"""
        rows = sys_guard.suppression_rows(CFG)
        self.bubble.popup()
        self.bubble.append_status('🚫 当前误报静默：' + (
            '；'.join(f'{r["label"]}（{r["until"]}）' for r in rows)
            if rows else '无'))
        self.bubble.append_status('在聊天框说「恢复告警」可全部恢复，说「这是误报」可新增静默。')

    def demo_sys_alert(self):
        """课堂演示：发一条与真实告警同结构的样例，走完整告警链路"""
        if not sys_guard.available():
            self.bubble.append_status('🛡 主机监控不可用：缺少 psutil 依赖。')
            return
        SYS_BRIDGE.finding.emit(self.guard.demo_alert())

    # ---------- 一键演示（v2.7）：独立沙箱，结束恢复原状 ----------
    def toggle_demo(self):
        """托盘第一项：没在演示就开始，正在演示就结束。"""
        if self.demo is None:
            self.start_demo()
        else:
            self.stop_demo()

    def start_demo(self):
        if self.demo is not None:
            return
        try:
            session = demo_mode.DemoSession(CFG)
            base = session.start()          # 起本地靶场 + 抓真实页面打分
            steps = session.steps()
        except Exception as e:
            self.bubble.append_status('演示启动失败：' + str(e)[:80])
            return
        # 记录演示前状态：真实弹窗、主机轮询、当前形象
        self.demo_prev = {
            'guard': bool(self.guard_timer.isActive()),
            'alert_visible': bool(self.alert_card.isVisible()),
            'alert_data': self.alert_card.data,
            'mini_visible': bool(self.mini_hint.isVisible()),
            'site_visible': bool(self.site_card.isVisible()),
            'task_visible': bool(self.task_card.isVisible()),
            'bubble_visible': bool(self.bubble.isVisible()),
            'mode': self.mode,
        }
        # 暂停真实轮询：避免演示途中混入真实告警（真实告警会读站点记忆）
        try:
            self.guard_timer.stop()
            for w in (self.alert_card, self.mini_hint, self.site_card,
                      self.task_card, self.bubble):
                if w.isVisible():
                    w.hide()
        except Exception:
            pass
        self.demo = session
        self.demo_site = session.site
        self.demo_steps = steps
        self.demo_step_idx = 0
        if self.a_demo is not None:
            self.a_demo.setText(demo_mode.DEMO_STOP_LABEL)
        self.last_active = time.time()
        # Doro 自己拉起靶场并打开浏览器：用户能亲眼看到真实页面与真实弹窗
        try:
            if not QDesktopServices.openUrl(QUrl(base + '/')):
                self.bubble.append_status('浏览器没能自动打开，请手动访问 ' + base)
        except Exception as e:
            self._log_err('demo_open_browser', e)
        self.demo_card.apply_scale()
        self.demo_card.set_font(int(CFG.get('chat_font', 20) or 20))
        self._log_demo('start_demo · %d 幕' % len(steps))
        try:
            self.demo_show(0)
        except Exception as e:
            self._log_err('demo_show0', e)
        try:
            self.demo_open(0)
        except Exception as e:
            self._log_err('demo_open0', e)
        try:
            self.tray.showMessage(
                'Doro 一键演示开始 🎬',
                '已自动打开本地靶场。每一幕都是真实页面：XSS 会真的弹窗，'
                'Doro 会按真实规则打分并弹出真实告警卡。按「下一幕」继续，右键第一项可随时结束。',
                QSystemTrayIcon.Information, 5000)
        except Exception:
            pass

    def demo_show(self, i):
        """只切换卡片；打开浏览器与触发告警交给 demo_open，避免回看时重复弹窗。"""
        if self.demo is None or not self.demo_steps:
            return
        # 越界一律夹紧，绝不因为下标越界而把演示结束掉
        try:
            i = int(i)
        except Exception:
            i = 0
        i = max(0, min(i, len(self.demo_steps) - 1))
        self.demo_step_idx = i
        self.demo_card.show_step(self.demo_steps[i])

    def demo_open(self, i):
        """打开第 i 幕的真实页面；高风险幕再走 18777 真实告警链路。"""
        if self.demo is None or not self.demo_steps:
            return
        try:
            i = int(i)
        except Exception:
            return
        if i < 0 or i >= len(self.demo_steps):
            return
        step = self.demo_steps[i]
        url = step.get('url') or ''
        if url:
            try:
                QDesktopServices.openUrl(QUrl(url))
            except Exception as e:
                self._log_err('demo_open', e)
        if not step.get('alert'):
            return
        port = int(CFG.get('alert_port', 18777) or 18777)

        def work():
            err = ''
            try:
                err = self.demo.push_alert(i, port=port)
            except Exception as e:
                err = str(e)[:120]
            if err:
                # 端口没监听（例如另一实例占着）时兜底走同一入口，
                # 保证用户仍然看到真实告警卡，而不是"演示没反应"。
                try:
                    payload = self.demo.alert_payload(i)
                    if payload:
                        BRIDGE.alertReceived.emit(payload)
                except Exception:
                    pass

        try:
            threading.Thread(target=work, daemon=True).start()
        except Exception as e:
            self._log_err('demo_open_thread', e)
            try:
                payload = self.demo.alert_payload(i)
                if payload:
                    BRIDGE.alertReceived.emit(payload)
            except Exception:
                pass

    def demo_next(self):
        if self.demo is None:
            return
        nxt = self.demo_step_idx + 1
        if nxt >= len(self.demo_steps):
            self.stop_demo()
        else:
            self.demo_show(nxt)
            self.demo_open(nxt)

    def demo_previous(self):
        """用户控制进度：上一幕；只回看卡片，不重复打开页面/弹告警。"""
        if self.demo is None:
            return
        prev = self.demo_step_idx - 1
        if prev >= 0:
            self.demo_show(prev)

    def stop_demo(self):
        """收尾：关闭演示窗，恢复演示前的弹窗、形象与主机轮询。

        用 finally 包住每一步，任何一处异常都不能把用户留在「演示中」状态。
        """
        session, prev = self.demo, self.demo_prev
        self.demo = None                 # 先清，避免 DemoCard.closeEvent 递归
        self.demo_prev = None
        if session is not None:
            self._log_demo('stop_demo')
        try:
            self.demo_timer.stop()
        except Exception:
            pass
        try:
            if self.demo_site is not None:
                self.demo_site.stop()
        except Exception as e:
            self._log_err('demo_site_stop', e)
        finally:
            self.demo_site = None
        try:
            self.demo_card.hide()
        except Exception:
            pass
        if self.a_demo is not None:
            self.a_demo.setText(demo_mode.DEMO_MENU_LABEL)
        try:
            if prev:
                if prev.get('alert_visible') and prev.get('alert_data'):
                    self.alert_card.show_alert(prev['alert_data'])
                elif prev.get('alert_visible'):
                    self.alert_card.show(); self.alert_card.raise_(); self.place_alert()
                for key, w in (('mini_visible', self.mini_hint),
                               ('site_visible', self.site_card),
                               ('task_visible', self.task_card),
                               ('bubble_visible', self.bubble)):
                    if prev.get(key):
                        w.show(); w.raise_()
                if prev.get('mode') and self.mode != prev['mode']:
                    self.mode = prev['mode']
                self.set_alert(bool(prev.get('alert_visible')))
                # 严格恢复到演示前的轮询状态，不依赖 CFG 推断
                if prev.get('guard'):
                    try:
                        self.a_guard.blockSignals(True)
                        self._sync_guard_timer()
                        self.a_guard.blockSignals(False)
                    except Exception:
                        self._sync_guard_timer()
                else:
                    self.guard_timer.stop()
        except Exception as e:
            self._log_err('demo_restore', e)
        intact = bool(session and session.intact())
        try:
            self.tray.showMessage(
                'Doro 演示结束',
                '已恢复演示前的状态：站点记忆、设置、弹窗与主机监控都没变。'
                if intact else '配置对账异常，详情见 doro_crash.log。',
                QSystemTrayIcon.Information, 3000)
        except Exception:
            pass

    # ---------- 桌面智能体：受限任务执行（v2.6） ----------
    def open_task(self, seed=None):
        """托盘入口：打开任务卡。本地规则解析，不需要大模型 API。"""
        self.last_active = time.time()
        if not CFG.get('task_agent_enabled', True):
            try:
                self.tray.showMessage(
                    '任务执行已关闭',
                    '托盘 → ⚙ 设置中心 → 🤖 任务与交互，可以重新开启。',
                    QSystemTrayIcon.Information, 3500)
            except Exception:
                pass
            return
        if self.mode == 'peek':
            self.exit_peek()
        self.task_card.popup(seed)

    def run_command(self, text):
        """给托盘快捷动作 / 语音 / 主动搭话用：直接把一句指令交给任务卡。"""
        self.open_task()
        self.task_card._preset(str(text))

    def task_ctx(self):
        """构造 task_agent 的执行上下文。

        handler 只做「读系统指标 / 改配置 / 写自己的数据目录 / 结束指定 PID」，
        绝不读文件内容、不抓包、不上传、不模拟键鼠。UI 相关动作通过 Qt 信号
        回主线程，避免在工作线程里碰窗口。
        """
        cfg = CFG
        psutil_mod = getattr(sys_guard, 'psutil', None)

        def _status():
            return sys_guard.Guard(cfg).status()

        def h_sys_status(a, c):
            s = _status()
            if not s.get('ok'):
                return {'ok': False, 'title': '系统体检失败',
                        'lines': [str(s.get('error', '采集失败'))], 'level': 'warn',
                        'summary': '采集失败'}
            top = '、'.join(f'{n} {v}%' for n, v, _ in s['top'][:3]) or '（无）'
            return {'ok': True, 'title': '系统体检', 'level': 'info',
                    'lines': [f"时间：{s['time']}",
                              f"CPU：{s['cpu']}%（告警阈值 {s['cpu_limit']:.0f}%）",
                              f"进程数：{s['proc_count']}　占用最高：{top}",
                              f"累计流量：上行 {s['sent_mb']} MB / 下行 {s['recv_mb']} MB",
                              '数据来源：本机 psutil，未读取任何文件内容。'],
                    'summary': f"CPU {s['cpu']}%，进程 {s['proc_count']} 个，占用最高 {top}"}

        def h_top_procs(a, c):
            s = _status()
            if not s.get('ok'):
                return {'ok': False, 'title': '读取进程失败',
                        'lines': [str(s.get('error', ''))], 'level': 'warn',
                        'summary': '读取进程失败'}
            n = max(1, min(10, int(a.get('n', 5) or 5)))
            rows = [f'{i}. {name}  CPU {v}%  (PID {pid})'
                    for i, (name, v, pid) in enumerate(s['top'][:n], 1)]
            return {'ok': True, 'title': f'CPU 占用最高的 {min(n, len(s["top"]))} 个进程',
                    'level': 'info', 'lines': rows or ['（暂无数据）'],
                    'summary': '；'.join(rows[:3])}

        def h_recent_alerts(a, c):
            rows = list(reversed(sys_guard.RECENT_ALERTS))[:8]
            if not rows:
                return {'ok': True, 'title': '近期主机告警', 'level': 'info',
                        'lines': ['目前没有记录到异常告警 ✅'],
                        'summary': '目前没有告警'}
            out = [f"{r['time']}  [{r['level']}] {r['title']} — {r['subject']}"
                   for r in rows]
            return {'ok': True, 'title': f'近期告警（最近 {len(out)} 条）',
                    'level': 'warn', 'lines': out,
                    'summary': f'最近 {len(out)} 条告警，最新：{rows[0]["title"]}'}

        def h_site_records(a, c):
            rows = site_learning.rows(cfg)[:10]
            if not rows:
                return {'ok': True, 'title': '站点记忆', 'level': 'info',
                        'lines': ['还没有记住任何站点。把网址拖给 Doro 就能记下来。'],
                        'summary': '站点记忆为空'}
            out = [f'{h}  →  {d}　[{risk}] {label}　(命中 {hits} 次)'
                   for h, d, risk, label, _ts, hits in rows]
            return {'ok': True, 'title': f'已记住 {len(out)} 个站点', 'level': 'info',
                    'lines': out, 'summary': f'已记住 {len(out)} 个站点'}

        def h_guard_status(a, c):
            on = bool(cfg.get('sys_guard_enabled', True))
            return {'ok': True, 'title': '主机监控状态', 'level': 'info',
                    'lines': [f'总开关：{"开启 ✅" if on and sys_guard.available() else "关闭 / 不可用"}',
                              f'采样间隔：{cfg.get("sys_interval_sec", 5)} 秒',
                              f'CPU 告警阈值：{cfg.get("sys_cpu_pct", 90)}%（连续 {cfg.get("sys_cpu_hold", 3)} 次）',
                              f'单进程 CPU 阈值：{cfg.get("sys_proc_cpu_pct", 70)}%',
                              f'流量阈值：{cfg.get("sys_net_kbps", 5120)} KB/s',
                              f'规则：整机 CPU {"开" if cfg.get("sys_watch_cpu", True) else "关"} / '
                              f'进程 {"开" if cfg.get("sys_watch_proc", True) else "关"} / '
                              f'流量 {"开" if cfg.get("sys_watch_net", True) else "关"}',
                              f'psutil 依赖：{"已就绪" if sys_guard.available() else "缺失"}'],
                    'summary': '主机监控' + ('开启' if on else '关闭')}

        def h_net(a, c):
            if psutil_mod is None:
                return {'ok': False, 'title': '网络连接不可用',
                        'lines': ['缺少 psutil 依赖。'], 'level': 'warn',
                        'summary': '缺少 psutil'}
            try:
                conns = psutil_mod.net_connections(kind='inet')
            except Exception as e:
                return {'ok': False, 'title': '读取连接失败',
                        'lines': [f'系统拒绝了枚举请求：{str(e)[:100]}',
                                  'Doro 不会为此申请管理员权限。'],
                        'level': 'warn', 'summary': '读取连接失败'}
            est = [x for x in conns if getattr(x, 'status', '') == 'ESTABLISHED']
            listen = [x for x in conns if getattr(x, 'status', '') == 'LISTEN']
            remote = {}
            for x in est:
                if x.raddr:
                    remote[x.raddr.ip] = remote.get(x.raddr.ip, 0) + 1
            out = [f'当前外联（ESTABLISHED）：{len(est)} 条',
                   f'本机监听（LISTEN）：{len(listen)} 个端口']
            for ip, n in sorted(remote.items(), key=lambda kv: -kv[1])[:6]:
                out.append(f'远端 {ip}：{n} 条连接')
            out.append('只读取本机连接计数，不抓包、不记录通信内容。')
            return {'ok': True, 'title': '本机网络连接概况', 'level': 'info',
                    'lines': out, 'summary': f'外联 {len(est)} 条，监听 {len(listen)} 个端口'}

        def h_help(a, c):
            return {'ok': True, 'title': 'Doro 能做的事', 'level': 'info',
                    'lines': task_agent.help_lines(),
                    'summary': '已列出全部白名单工具'}

        def h_kill(a, c):
            pid = int(a.get('pid'))
            if psutil_mod is None:
                return {'ok': False, 'title': '无法结束进程',
                        'lines': ['缺少 psutil 依赖。'], 'level': 'warn',
                        'summary': '缺少 psutil'}
            try:
                p = psutil_mod.Process(pid)
                name = p.name()
                p.terminate()           # 先友好退出，不强制 kill
            except Exception as e:
                return {'ok': False, 'title': '结束进程失败',
                        'lines': [f'PID {pid}：{str(e)[:120]}',
                                  '可能是权限不足或进程已退出；Doro 不会提权。'],
                        'level': 'warn', 'summary': f'结束 PID {pid} 失败'}
            return {'ok': True, 'title': '已请求结束进程', 'level': 'warn',
                    'lines': [f'已向 {name} (PID {pid}) 发送退出请求。',
                              '系统关键进程与 Doro 自身在解析阶段就被拒绝。'],
                    'summary': f'已请求结束 {name} (PID {pid})'}

        def h_guard_toggle(a, c):
            on = bool(a.get('on'))
            cfg['sys_guard_enabled'] = on
            try:
                cm.save_config(cfg)
            except Exception:
                pass
            self.guard.reload(cfg)
            return {'ok': True, 'title': '主机监控已' + ('开启' if on else '关闭'),
                    'level': 'info', '_sync_guard': True,
                    'lines': [f'总开关已设为：{"开启" if on else "关闭"}',
                              '进程 / CPU / 流量异常检测随之启停，配置已保存。'],
                    'summary': '主机监控已' + ('开启' if on else '关闭')}

        def h_site_decision(a, c):
            host = str(a.get('host') or '')
            if not host:
                return {'ok': False, 'title': '没识别到域名',
                        'lines': ['请明确说出域名，例如「隔离 example.com」。'],
                        'level': 'warn', 'summary': '没识别到域名'}
            dec = 'continue' if a.get('decision') == 'continue' else 'avoid'
            ok = site_learning.set_decision(cfg, host, dec)
            if not ok:
                # 该域名还没进过记忆：补一条最小记录，不编造风险结论
                site_learning.remember(cfg, 'https://' + host, dec,
                                       {'risk': 'unknown', 'label': '手动设置',
                                        'reasons': ['由任务指令手动设置'],
                                        'advice': '按你的选择处理', 'source': 'local'})
            cn = '继续访问（以后只弹小窗）' if dec == 'continue' else '不再访问（仍弹完整告警）'
            return {'ok': True, 'title': '站点访问决定已更新', 'level': 'warn',
                    'lines': [f'{host} → {cn}', '已写入站点记忆，插件高危处置前会查询这个决定。'],
                    'summary': f'{host} 设为 {cn}'}

        def h_report(a, c):
            import datetime
            s = _status()
            ts = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            lines = ['Doro 智能安全桌宠 · 本机安全报告', '生成时间：' + ts, '',
                     '一、系统状态（本机 psutil 采集）']
            if s.get('ok'):
                lines += [f'  CPU：{s["cpu"]}%', f'  进程数：{s["proc_count"]}',
                          f'  累计流量：上行 {s["sent_mb"]} MB / 下行 {s["recv_mb"]} MB',
                          '  CPU 占用最高：' + ('、'.join(
                              f'{n} {v}%' for n, v, _ in s['top'][:5]) or '（无）')]
            else:
                lines.append('  采集失败：' + str(s.get('error', '')))
            lines += ['', '二、近期主机告警（内存记录，重启程序后清空）']
            rows = list(reversed(sys_guard.RECENT_ALERTS))[:10]
            lines += ([f'  {r["time"]}  [{r["level"]}] {r["title"]} — {r["subject"]}'
                       for r in rows] or ['  （无）'])
            lines += ['', '三、站点访问决定']
            sr = site_learning.rows(cfg)[:10]
            lines += ([f'  {h} → {d}  [{risk}] {label}' for h, d, risk, label, _t, _n in sr]
                      or ['  （无）'])
            lines += ['', '四、说明',
                      '  本报告只含本机系统指标与用户自己的选择，不含页面正文、密码或 API Key。',
                      '  Doro 只报警与呈现，不自动阻断、不上传任何数据。']
            try:
                out_dir = os.path.join(cm.APP_DIR, 'reports')
                os.makedirs(out_dir, exist_ok=True)
                path = os.path.join(out_dir, 'Doro安全报告_' + datetime.datetime.now().strftime(
                    '%Y%m%d_%H%M%S') + '.txt')
                with open(path, 'w', encoding='utf-8') as fp:
                    fp.write('\n'.join(lines))
            except Exception as e:
                return {'ok': False, 'title': '报告写入失败',
                        'lines': [str(e)[:120]], 'level': 'warn', 'summary': '报告写入失败'}
            return {'ok': True, 'title': '安全报告已生成', 'level': 'info',
                    'lines': ['已保存到：' + path, f'共 {len(lines)} 行，内容只来自本机。',
                              '这是 Doro 自己的数据目录，不会动你其他文件。'],
                    'summary': '安全报告已保存到 ' + path}

        def h_open_settings(a, c):
            tab = int(a.get('tab', 0) or 0)
            self.task_card.bridge.openSettings.emit(tab)
            return {'ok': True, 'title': '正在打开设置中心', 'level': 'info',
                    'lines': [f'已请求打开第 {tab} 个页签。'], 'summary': '正在打开设置中心'}

        # ---- v2.9.9 工具白名单扩容：动作类都要 confirmed，整理可撤销 ----
        def h_multi_step_preview(a, c):
            m = dp.multi_step_plan(a.get('root'))
            lines = [m['headline'], ''] + [s['title'] + '：' + s['detail'] for s in m['steps']]
            lines += ['', '预览里每个文件将去哪儿都在「新功能面板 → 整理下载」里列着，'
                      '说「确认整理」才真的动。']
            return {'ok': True, 'title': '多步整理计划（只看不动）', 'level': 'info',
                    'lines': lines, 'summary': m['headline']}

        def h_open_web(a, c):
            url = str(a.get('url') or '')
            if not url.lower().startswith(('http://', 'https://')) or ' ' in url:
                return {'ok': False, 'title': '网址不合法', 'level': 'warn',
                        'lines': ['只接受 http/https 网址。'], 'summary': '网址不合法'}
            QDesktopServices.openUrl(QUrl(url))
            return {'ok': True, 'title': '已在默认浏览器打开', 'level': 'info',
                    'lines': [url, 'Doro 只是把网址交给浏览器，没有读取页面内容。'],
                    'summary': '已打开 ' + url}

        def h_open_file(a, c):
            p = os.path.abspath(str(a.get('path') or ''))
            home = os.path.normcase(os.path.abspath(os.path.expanduser('~')))
            if not os.path.normcase(p).startswith(home + os.sep) or not os.path.exists(p):
                return {'ok': False, 'title': '文件不可用', 'level': 'warn',
                        'lines': ['只允许打开用户目录里存在的文件。'], 'summary': '文件不可用'}
            try:
                os.startfile(p)
            except Exception as e:
                return {'ok': False, 'title': '打开失败', 'level': 'warn',
                        'lines': [str(e)[:120]], 'summary': '打开失败'}
            return {'ok': True, 'title': '已用默认程序打开', 'level': 'info',
                    'lines': [p], 'summary': '已打开 ' + os.path.basename(p)}

        def h_organize_downloads(a, c):
            plan = dp.organize_plan(a.get('root'))
            if not plan['moves']:
                return {'ok': True, 'title': '没什么要整理的', 'level': 'info',
                        'lines': ['下载目录里没有可归类的文件。'], 'summary': '没什么要整理的'}
            r = dp.organize_apply(plan)
            return {'ok': r['moved'] > 0, 'title': '下载目录已整理', 'level': 'info',
                    'lines': ['移动 %d 个文件到 %s' % (r['moved'], plan['target_root']),
                              '没有删除任何文件，可随时点「撤销上次整理」还原。'],
                    'summary': '已整理 %d 个文件，可撤销' % r['moved']}

        def name_of(pid):
            if psutil_mod is None:
                return ''
            try:
                return psutil_mod.Process(int(pid)).name()
            except Exception:
                return ''

        return {
            'cfg': cfg, 'name_of': name_of,
            'handlers': {
                'sys_status': h_sys_status, 'top_procs': h_top_procs,
                'recent_alerts': h_recent_alerts, 'site_records': h_site_records,
                'guard_status': h_guard_status, 'net_connections': h_net,
                'help': h_help, 'kill_process': h_kill,
                'guard_toggle': h_guard_toggle, 'site_decision': h_site_decision,
                'security_report': h_report, 'open_settings': h_open_settings,
                'multi_step_preview': h_multi_step_preview, 'open_web': h_open_web,
                'open_file': h_open_file, 'organize_downloads': h_organize_downloads,
            },
        }

    # ---------- 主动搭话（v2.6） ----------
    def _proactive_tick(self, snap):
        """复用监控那一次的采集结果，判断要不要主动开口（不额外遍历进程表）。"""
        hint = sys_guard.proactive_check(snap, CFG, self._proactive_state)
        if hint:
            SYS_BRIDGE.proactive.emit(hint)

    def on_proactive(self, hint):
        """主线程：轻量小窗 + 可选语音，不切警示脸、不抢焦点。"""
        self.last_active = time.time()
        text = str(hint.get('text', ''))
        self.bubble.append_status('💬 Doro 主动说：' + text)
        try:
            self.tray.showMessage('Doro 想说一句', text,
                                  QSystemTrayIcon.Information, 6000)
        except Exception:
            pass
        if CFG.get('proactive_voice', False) and not CFG.get('mute_all', False):
            try:
                self.speaker.speak(text)
            except Exception:
                pass

    def demo_proactive(self):
        """课堂演示：不等阈值，直接让 Doro 主动说一句"""
        SYS_BRIDGE.proactive.emit({
            'text': '主人，CPU 已经连续几次偏高了 (｡•́︿•̀｡) 要不要让我看看是哪个进程在占资源？',
            'level': 'warn', 'cpu': 92.0, 'mem': 71.0})

    # ---------- 桌宠形象：像素 Doro / Live2D ----------
    def apply_appearance(self):
        if self.l2d is not None:
            try:
                self.l2d.setParent(None)
                self.l2d.deleteLater()
            except Exception:
                pass
            self.l2d = None
        mode = CFG.get('appearance', 'pixel')
        rel = CFG.get('live2d_model', '')
        if mode == 'live2d' and rel and os.path.exists(live2d_view.model_path(rel)):
            s = max(0.5, min(2.0, float(CFG.get('live2d_scale', 1.0) or 1.0)))
            w, h = int(live2d_view.W * s), int(live2d_view.H * s)
            try:
                # Cubism 3.x 及以上的 .model3.json 全部可动（含旧版 moc3，动作/物理/语音都在）；
                # Cubism 2（.moc）/ 纯贴图包一律静态立绘。
                # 损坏的 moc3 和未规范化的紧凑 JSON 会在 C++ 层段错误（拦不住），
                # 由 render_ready 门禁（JSON 规范化 + 子进程探针）双保险防闪退。
                is_model3 = (str(rel).lower().endswith('.model3.json')
                             and os.path.exists(live2d_view.model_path(rel)))
                moc_ok = is_model3
                if moc_ok:
                    # 总门禁：JSON 规范化（防 CubismJson 解析崩溃）
                    # + 子进程探针（防损坏 moc3 段错误），双保险防闪退
                    moc_ok, _why = live2d_view.render_ready(rel)
                if moc_ok and live2d_view.available():
                    self.l2d = live2d_view.Live2DCanvas(
                        self, rel, int(CFG.get('live2d_fps', 30) or 30))
                else:
                    self.l2d = live2d_view.StaticPreview(self, rel)
                self.l2d.setFixedSize(w, h)
                self.l2d.move(0, 0)
                if hasattr(self.l2d, 'set_voice_options'):
                    self.l2d.set_voice_options(
                        bool(CFG.get('live2d_voice', True)),
                        bool(CFG.get('live2d_voice_fallback', False)),
                        self._on_model_voice)
                self.l2d.setAcceptDrops(False)   # 让拖放事件冒泡到 Pet
                self.l2d.show()
                self.setFixedSize(w, h)
                scr = QApplication.desktop().availableGeometry()
                self.base_y = max(scr.top() + 8, min(self.base_y, scr.bottom() - h - 8))
            except Exception as e:
                self.l2d = None
                self._log_err('Live2D', e)
                self.apply_scale()
        else:
            self.apply_scale()
        # v2.9.8 修复：不透明度滑块对像素形象也要生效。
        # 原来只有 Live2D 分支设 setWindowOpacity，像素形象被写死 1.0，
        # 用户在设置里拖「不透明度」完全没有反应。现在两种形象统一应用配置值。
        try:
            _op = float(CFG.get('live2d_opacity', 1.0) or 1.0)
        except (TypeError, ValueError):
            _op = 1.0
        self.setWindowOpacity(max(0.2, min(1.0, _op)))
        try:
            live2d_view.set_click_through(
                int(self.winId()), bool(CFG.get('live2d_click_through', False)))
        except Exception:
            pass
        self.update()

    def _on_model_voice(self, path, group='', no=-1):
        """Live2D 动作触发的模型语音；Doro 播报（含安全告警）优先级更高"""
        if CFG.get('mute_all', False):
            return                  # 托盘一键禁音
        if not CFG.get('live2d_voice', True):
            return
        try:
            if HAS_QTMEDIA and self.player.state() == QMediaPlayer.PlayingState:
                return              # 正在 TTS 播报，不要两种声音叠在一起
        except Exception:
            pass
        ok, msg = self.model_voice.play(path)
        if not ok:
            self._log_err('Live2D语音', msg)

    def _log_err(self, tag, e):
        try:
            with open(os.path.join(BASE, 'doro_crash.log'), 'a', encoding='utf-8') as fp:
                fp.write('[%s] %s\n' % (tag, e))
        except Exception:
            pass

    def _log_demo(self, tag, detail=''):
        """演示生命周期留痕：谁在什么调用栈下结束了演示，一目了然。"""
        try:
            import traceback
            frame = ''.join(traceback.format_stack()[-7:-1]) if not detail else ''
            with open(os.path.join(BASE, 'doro_crash.log'), 'a', encoding='utf-8') as fp:
                fp.write('\n[demo %s] %s\n%s%s\n'
                         % (time.strftime('%H:%M:%S'), tag, detail, frame))
        except Exception:
            pass

    def toggle_visible(self):
        self.setVisible(not self.isVisible())

    def paintEvent(self, e):
        if self.l2d is not None and self.l2d.isVisible():
            return                      # Live2D 由 OpenGL 子控件自己画
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform, False)  # 像素风保持硬边
        key = 'normal'
        if self.mode == 'alert':
            key = 'alert'
        elif self.mode == 'listen':
            key = 'listen'
        elif self.mode == 'talk':
            key = 'talk' if (self.phase // 9) % 2 == 0 else 'normal'
        elif self.mode == 'run':
            key = 'run1' if (self.phase // 3) % 2 == 0 else 'run2'
        elif self.mode == 'peek':
            key = 'peek_left' if self.peek_side == 'left' else 'peek_right'
        img = self.imgs.get(key) or self.imgs.get('normal')
        if img is None or img.isNull():
            return
        if self.mode in ('run', 'talk') and self.face < 0:
            img = img.transformed(QTransform().scale(-1, 1))
        x = (self.width() - img.width()) // 2
        y = (self.height() - img.height()) // 2
        p.drawPixmap(x, y, img)

    # ---------- 行为状态机 ----------
    def is_peeking(self):
        """是否处在屏幕左/右边缘（半身探出）"""
        scr = QApplication.desktop().availableGeometry(self)
        return (self.x() <= scr.left() + 4) or (self.x() + self.width() >= scr.right() - 4)

    def start_run(self):
        """闲置太久：站起来满屏幕跑（边缘趴看时不跑）"""
        if self.mode in ('alert', 'listen', 'talk', 'run'):
            return
        if self.enable_peek and self.is_peeking():
            return
        if self.bubble.isVisible() or self.dragging:
            return
        scr = QApplication.desktop().availableGeometry(self)
        self.base_y = max(scr.top() + 8, min(self.base_y, scr.bottom() - self.height() - 8))
        self.run_ticks = 0
        self.run_hops = 0
        self.run_target = self._rand_target()
        self.mode = 'run'
        self.update()

    def _rand_target(self):
        import random
        scr = QApplication.desktop().availableGeometry(self)
        lo, hi = scr.left() + 8, max(scr.left() + 9, scr.right() - self.width() - 8)
        return random.randint(lo, hi)

    def _step_run(self):
        step = max(5, int(9 * self.scale))
        self.run_ticks += 1
        if self.run_target is None:
            self.run_target = self._rand_target()
        dx = self.run_target - self.x()
        self.face = 1 if dx >= 0 else -1
        if abs(dx) <= step:
            self.move(self.run_target, self.base_y)
            self.run_target = None
            self.run_hops += 1
            if self.run_hops >= 3 or self.run_ticks > 260:
                self.end_run()
        else:
            bob = int(5 * self.scale * abs((self.phase % 16) - 8) / 8)
            self.move(self.x() + (step if dx > 0 else -step), self.base_y - bob)
        if self.run_ticks > 260:
            self.end_run()

    def end_run(self):
        self.mode = 'normal'
        self.run_target = None
        self.run_ticks = 0
        self.run_hops = 0
        self.face = 1
        self.last_active = time.time()      # 跑完重新计时，不会一直跑不停
        self.update()

    def _check_idle_run(self):
        if self.idle_run_sec <= 0 or self.mode != 'normal':
            return
        if self.dragging or self.hover or self.bubble.isVisible() \
                or self.alert_card.isVisible():
            return
        if self.enable_peek and self.is_peeking():
            return          # 已在屏幕边趴着，不用到处跑
        if time.time() - self.last_active >= self.idle_run_sec:
            self.start_run()

    def _maybe_snap_edge(self):
        """松手时若靠近屏幕左右边缘 → 吸附并趴下偷看（带滑入动画）"""
        if not self.enable_peek:
            return
        scr = QApplication.desktop().availableGeometry(self)
        margin = int(70 * self.scale)
        w = self.width()
        start_x = self.x()
        if self.x() - scr.left() <= margin:
            self.peek_side = 'left'
            target = scr.left() - int(w * 0.12)
        elif scr.right() - (self.x() + self.width()) <= margin:
            self.peek_side = 'right'
            target = scr.right() - w + int(w * 0.12)
        else:
            return
        self.mode = 'peek'
        self.peek_x = target
        self.run_target = None
        self.anim = QPropertyAnimation(self, b'pos', self)
        self.anim.setDuration(280)
        self.anim.setStartValue(QPoint(start_x, self.base_y))
        self.anim.setEndValue(QPoint(target, self.base_y))
        self.anim.setEasingCurve(QEasingCurve.OutBack)
        # 动画期间冻结聊天框摆位，结束后一次性对齐到新位置（消除边缘抽搐）
        self._freeze_bubble = True
        self.anim.finished.connect(self._on_snap_anim_finished)
        self.anim.start()
        self.update()

    def _on_snap_anim_finished(self):
        """趴边/滑动动画结束：解冻聊天框，让它按最终位置摆一次。"""
        self._freeze_bubble = False
        if getattr(self, 'bubble', None) is not None:
            self.place_bubble()
        self.update()

    def exit_peek(self):
        """从趴边状态回到桌面内（被点击/拖动时调用）"""
        if self.mode != 'peek':
            return
        if self.anim is not None:
            try:
                self.anim.finished.disconnect(self._on_snap_anim_finished)
            except Exception:
                pass
            self.anim.stop()
        self._freeze_bubble = False   # stop() 不触发 finished，手动解冻
        scr = QApplication.desktop().availableGeometry(self)
        if self.peek_side == 'left':
            x = scr.left() + int(10 * self.scale)
        else:
            x = scr.right() - self.width() - int(10 * self.scale)
        self.peek_side = None
        self.mode = 'normal'
        self.move(x, self.base_y)
        self.last_active = time.time()
        self.update()

    def tick(self):
        # 定时器槽里抛异常会让 Qt 直接 abort（表现为无提示闪退），这里兜住并记日志
        try:
            self._tick_impl()
        except Exception as e:
            import traceback
            print('[tick]', e)
            try:
                with open(os.path.join(BASE, 'doro_crash.log'), 'a', encoding='utf-8') as fp:
                    fp.write('\n[tick] %s\n%s\n' % (e, traceback.format_exc()))
            except Exception:
                pass

    def _tick_impl(self):
        self.phase += 1
        if self.l2d is not None and CFG.get('live2d_eye_track', True):
            try:
                cp = QCursor.pos()
                self.l2d.eye_track(cp.x(), cp.y())
            except Exception:
                pass
        if self.mode == 'run':
            self._step_run()
        elif self.mode == 'peek':
            # 趴边偷看：轻微呼吸 + 每隔约 14 秒缩回屏幕外躲一下再探出来
            w = self.width()
            hide = int(w * 0.55)
            cyc = self.phase % 240
            px = getattr(self, 'peek_x', self.x())
            if 170 <= cyc < 196:       # 躲起来（1.5 秒）
                x = px + (-hide if self.peek_side == 'left' else hide)
            else:
                x = px
            bob = int(2 * self.scale * abs((self.phase % 40) - 20) / 20)
            if (self.x(), self.y()) != (x, self.base_y - bob):
                self.move(x, self.base_y - bob)
        elif not (self.hover or self.dragging):     # 悬停/拖拽时停止浮动（否则双击点不稳）
            bob = int(6 * self.scale * abs((self.phase % 120) - 60) / 60)
            self.move(self.x(), self.base_y - bob)
        self._check_idle_run()
        self.update()
        self.place_bubble()
        self.place_alert()

    def enterEvent(self, e):
        self.hover = True

    def leaveEvent(self, e):
        self.hover = False

    def place_alert(self):
        """告警卡片贴在 Doro 左/右侧，同样跟随"""
        c = self.alert_card
        if not c.isVisible():
            return
        scr = QApplication.desktop().availableGeometry(self)
        w, h = c.width(), c.height()
        g = self.geometry()
        x = g.right() + 14               # 先试右侧
        if x + w > scr.right() - 8:
            x = g.left() - w - 14        # 右边放不下换左侧
        x = max(scr.left() + 8, min(x, scr.right() - w - 8))
        y = max(scr.top() + 8, min(g.center().y() - h // 2, scr.bottom() - h - 8))
        if c.pos() != QPoint(x, y):
            c.move(x, y)

    def mousePressEvent(self, e):
        self.last_active = time.time()
        if e.button() == Qt.LeftButton:
            if self.mode == 'peek':
                self.exit_peek()        # 拖出来 = 结束趴看
            if self.l2d is not None and hasattr(self.l2d, 'tap'):
                self.l2d.tap()          # 点一下触发随机动作
            self.dragging = True
            self.drag_off = e.globalPos() - self.pos()
            self.drag_off_y = self.base_y - self.y()
            self.begin_group_drag(e.globalPos())
        elif e.button() == Qt.RightButton:
            if self.bubble.isVisible():
                self.bubble.hide()      # 再点一次右键 = 收起
            else:
                self.open_assistant()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.dragging = False
            self.end_group_drag()
            self.last_active = time.time()
            self._maybe_snap_edge()     # 拖到屏幕边缘 → 趴下偷看

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.LeftButton:
            self.last_active = time.time()
            # 不再单独 move 自己、也不再 place_bubble：联动组按同一位移
            # 带着聊天框与演示卡一起走，保持各自的相对位置。
            self.update_group_drag(e.globalPos())

    def model_rect(self):
        """桌宠「看得见的那一块」在屏幕上的矩形。

        Live2D 画布四周留了透明边，聊天框的尾巴要指向模型本体而不是画布边，
        所以往里收一圈；像素形象直接用窗口矩形。
        """
        g = self.geometry()
        if self.l2d is not None:
            w, h = g.width(), g.height()
            dx, dy = int(w * 0.14), int(h * 0.06)
            return QRect(g.left() + dx, g.top() + dy,
                         max(10, w - 2 * dx), max(10, h - 2 * dy))
        return QRect(g)

    def place_bubble(self):
        """聊天框吸附在桌宠身上：默认在它正上方，放不下就换到下方，
        并画一个指向它的小尾巴。

        拖过之后记住相对偏移（相对桌宠左上角），桌宠走到哪聊天框跟到哪；
        用户点 📌 脱离后（attached=False）不再自动摆放。
        """
        b = getattr(self, 'bubble', None)
        if b is None or not b.isVisible() or not getattr(b, 'attached', True):
            return
        # v2.9.8 修复：拖动 / 趴边滑动动画期间冻结摆位。
        # 否则动画把桌宠往屏幕边缘滑，这里每帧又按旧 offset 把聊天框拽回，
        # 两个方向反复拉扯就是"聊天框拖到边缘抽搐"的根因。
        if self.dragging or getattr(self, '_freeze_bubble', False):
            return
        scr = QApplication.desktop().availableGeometry(self)
        r = self.model_rect() if hasattr(self, 'model_rect') else QRect(self.geometry())
        w, h = b.width(), b.height()
        gap = 4
        off = getattr(b, 'offset', None)
        if off is not None:
            x, y = self.x() + off.x(), self.y() + off.y()
        else:
            y = r.top() - gap - h
            if y < scr.top() + 8:            # 上面放不下就放下面
                y = r.bottom() + gap
            x = r.center().x() - w // 2
        x = max(scr.left() + 8, min(x, scr.right() - w - 8))
        y = max(scr.top() + 8, min(y, scr.bottom() - h - 8))
        if b.pos() != QPoint(x, y):
            b.move(x, y)
        side = 'down' if (y + h / 2) < r.center().y() else 'up'
        b.set_tail(side, r.center().x() - x)

    # ---- 三窗口联动拖动：拖任意一个，其余可见成员按同一位移一起走 ----
    def _drag_group(self):
        """联动组：桌宠 + 吸附中的聊天框 + 演示卡。

        聊天框被用户用 📌 脱离之后就不算组员——拖桌宠不会把它一起拽走。
        """
        out = [self]
        b = getattr(self, 'bubble', None)
        if b is not None and b.isVisible() and getattr(b, 'attached', True):
            out.append(b)
        d = getattr(self, 'demo_card', None)
        if d is not None and d.isVisible():
            out.append(d)
        return out

    def begin_group_drag(self, global_pos):
        """按下时快照全部成员位置，之后按同一位移平移，避免逐步累加漂移。"""
        self._group_drag = {
            'origin': QPoint(global_pos),
            'pos': [(w, QPoint(w.pos())) for w in self._drag_group()],
            'moved': False,
        }

    def update_group_drag(self, global_pos):
        st = getattr(self, '_group_drag', None)
        if not st:
            return
        dx = global_pos.x() - st['origin'].x()
        dy = global_pos.y() - st['origin'].y()
        if dx or dy:
            st['moved'] = True
        for w, p in st['pos']:
            w.move(p.x() + dx, p.y() + dy)
        # 浮动基准跟着走，否则松手后 tick 会把桌宠拽回原高度
        self.base_y = self.y() + getattr(self, 'drag_off_y', 0)

    def end_group_drag(self):
        st = getattr(self, '_group_drag', None)
        self._group_drag = None
        # 拖动结束先解冻；若松手位置靠边，随后的 _maybe_snap_edge 会再冻结
        self._freeze_bubble = False
        if not st or not st.get('moved'):
            return
        for w, _p in st['pos']:
            if w is self:
                continue
            if w is getattr(self, 'bubble', None):
                if getattr(w, 'attached', True):
                    # 吸附中：记住新的相对位置，桌宠走哪它跟哪
                    w.offset = QPoint(w.x() - self.x(), w.y() - self.y())
                    w.user_moved = False
                else:
                    w.user_moved = True
            else:
                w.user_moved = True     # 演示卡：不再被自动摆放覆盖
        self.remember_group_pos()

    def remember_group_pos(self):
        """三者位置一起记下：重启后各自回原位，相对关系不丢。"""
        try:
            CFG['pet_pos'] = [int(self.x()), int(self.y())]
            b = getattr(self, 'bubble', None)
            if b is not None:
                CFG['chat_pos'] = [int(b.x()), int(b.y())]
                CFG['chat_attach'] = bool(getattr(b, 'attached', True))
                off = getattr(b, 'offset', None)
                CFG['chat_offset'] = ([int(off.x()), int(off.y())]
                                      if off is not None else None)
            d = getattr(self, 'demo_card', None)
            if d is not None and d.isVisible():
                CFG['demo_pos'] = [int(d.x()), int(d.y())]
            cm.save_config(CFG)
        except Exception:
            pass

    def mouseDoubleClickEvent(self, e):
        self.last_active = time.time()
        if self.mode == 'peek':
            self.exit_peek()
            return
        if self.voice.recording:
            self.voice.stop()       # 再双击 = 提前说完
        else:
            self.start_voice()

    def set_alert(self, on):
        self.alerting = on
        self.mode = 'alert' if on else 'normal'
        self.update()

    TIPS = [
        '提示：密码框如果是 http:// 开头，输入的密码可能被明文窃听哦！',
        '小知识：黑名单防不住变形攻击，白名单和编码才是正道～',
        '提示：陌生链接里的 <script> 可不是好东西，遇到可疑页面告诉我！',
        '小知识：PDO 预处理让 SQL 结构和参数分离，注入无从下手。',
        '提示：重要网站的 Cookie 都该加 HttpOnly，防止脚本偷会话。',
    ]

    def idle_tip(self):
        import random
        if not self.enable_tips:
            return
        if self.mode in ('run', 'peek') or self.bubble.isVisible():
            return
        self.last_active = time.time()
        tip = random.choice(self.TIPS)
        if HAS_QTMEDIA and self.speaker.enabled:
            self.bubble.view.append(f'<p style="color:#E074A0"><b>Doro：</b>{tip}</p>')
            self.bubble.history.append({'role': 'assistant', 'content': tip})
            self.speaker.speak(tip)      # tips 只用语音提醒，不弹聊天窗
        else:
            self.open_chat(seed=tip)     # 语音不可用时退回弹窗

    # ---- 演示 / 设置 ----
    def demo_run(self):
        """托盘菜单：立即跑一圈"""
        self.mode = 'normal'
        self.last_active = time.time()
        self.start_run()

    def demo_peek(self):
        """托盘菜单：去屏幕右边趴着"""
        if not self.enable_peek:
            self.open_chat(seed='我先在设置里打开「边缘趴看」才好趴给你看呀～')
            return
        scr = QApplication.desktop().availableGeometry(self)
        self.mode = 'normal'
        self.base_y = max(scr.top() + 8, min(self.base_y, scr.bottom() - self.height() - 8))
        self.peek_side = 'right'
        self.mode = 'peek'
        self.peek_x = scr.right() - self.width() + int(self.width() * 0.12)
        self.anim = QPropertyAnimation(self, b'pos', self)
        self.anim.setDuration(500)
        self.anim.setStartValue(QPoint(self.x(), self.base_y))
        self.anim.setEndValue(QPoint(scr.right() - self.width() + int(self.width() * 0.12),
                                     self.base_y))
        self.anim.setEasingCurve(QEasingCurve.InOutCubic)
        self._freeze_bubble = True
        self.anim.finished.connect(self._on_snap_anim_finished)
        self.anim.start()
        self.update()

    # ---------------------------------------------------------------- 增强包
    def open_plus_panel(self):
        """托盘「✨ 新功能面板…」：非模态，不置顶，不抢用户当前窗口。"""
        dlg = getattr(self, 'plus_dialog', None)
        if dlg is not None and dlg.isVisible():
            dlg.raise_()
            dlg.activateWindow()
            return
        try:
            import doro_plus_ui
            self.plus_dialog = doro_plus_ui.PlusPanel(self)
            self.plus_dialog.show()
        except Exception as e:
            self._plus_notify('Doro 新功能', '面板加载失败：%s' % e, True)

    def llm_ask(self, prompt):
        """给「体检结果说人话 / 追问」用；没配模型就返回 None，走本地模板。

        只走原有 llm_client 业务链路，不额外读取、导出或修改任何密钥。
        """
        try:
            if not llm_client.configured(CFG):
                return None
            out = llm_client.chat(CFG, [{'role': 'user', 'content': prompt}])
            if isinstance(out, str) and not out.startswith('（'):
                return out
        except Exception:
            pass
        return None

    def vision_ask(self, messages):
        """截图问 Doro：把图文消息交给已配置的 OpenAI 兼容视觉模型。

        没配模型返回 None，由界面走本地兜底说明；不额外读写任何密钥。
        """
        try:
            if not llm_client.configured(CFG):
                return None
            return llm_client.chat(CFG, messages)
        except Exception:
            return None

    def _plus_notify(self, title, text, warning=False):
        try:
            self.tray.showMessage(title, str(text)[:220],
                                  QSystemTrayIcon.Warning if warning
                                  else QSystemTrayIcon.Information, 5000)
        except Exception:
            pass

    def _plus_tick(self):
        """剪贴板危险命令提醒：纯本地，同一内容只提醒一次，粘贴前拦一句。

        剪贴板内容没变就不重复跑规则（3 秒一轮，复制大段文字时省不少 CPU）。
        """
        try:
            txt = QApplication.clipboard().text()
        except Exception:
            return
        try:
            fp = (len(txt), hash(txt[:4096]))
            if fp == getattr(self, '_last_clip_seen', None):
                return
            self._last_clip_seen = fp
        except Exception:
            pass
        try:
            r = dp.clipboard_check(txt)
        except Exception:
            return
        if r['hit'] and r.get('fingerprint') != getattr(self, '_last_clip_fp', ''):
            self._last_clip_fp = r['fingerprint']
            self._plus_notify('Doro 剪贴板提醒', r['warning'], r['level'] == 'high')

    def _plus_slow_tick(self):
        """10 分钟一次：磁盘预警 / 下载即体检 / 主动提醒 / 定时任务。"""
        # 磁盘空间预警
        try:
            plan = dp.organize_plan()          # 这一轮只扫一次，后面复用
            self._plus_plan = plan
            cleanable = plan.get('total', 0)
            st = dp.disk_status(cleanable=cleanable)
            if st.get('level') != 'ok':
                self._plus_notify('Doro 磁盘提醒', st['message'], st['level'] == 'danger')
        except Exception:
            pass
        # 下载即体检：新文件出现就自动跑一遍规则，弹一句结论
        try:
            r = dp.poll_downloads()
            for n in (r.get('new') or [])[:3]:
                info = file_assistant.inspect_file(os.path.join(r['root'], n), deep=False)
                words, _ = dp.plain_words(info, self.llm_ask)
                dp.note_alert({'rule': 'download_inspect', 'subject': n,
                               'level': info.get('verdict', 'unknown'),
                               'title': '下载即体检', 'site': ''})
                self._plus_notify('Doro 下载体检：' + n[:36], words.replace('\n', ' '),
                                  info.get('verdict') == 'danger')
        except Exception:
            pass
        # 行为轻提醒（久坐 / 安装包堆积 / 备份）
        try:
            try:
                plan = getattr(self, '_plus_plan', None) or {}
                installers = len([m for m in plan.get('moves', [])
                                  if m['category'] == '安装包'])
            except Exception:
                installers = 0
            st = {
                'idle_minutes': max(0.0, (time.time() -
                                    getattr(self, 'last_active', time.time())) / 60),
                'installers': installers,
                'important': len(file_assistant.list_tagged('重要')),
                'vaulted': len(dp.vault_list()),
            }
            for tip in dp.proactive_tips(st):
                self._plus_notify('Doro 小提醒', tip['text'])
        except Exception:
            pass
        # 定时任务：到点只报一句结论，不擅自执行动作
        try:
            for sid in dp.schedule_due(last_run=self._plus_last_run):
                self._plus_last_run[sid] = time.time()
                item = next((x for x in dp.schedule_list() if x['id'] == sid), {})
                if item.get('kind') == 'weekly_cleanup':
                    msg = '本周清理建议：下载目录可整理 %s，去新功能面板看预览。' % \
                          file_assistant.human_size(dp.organize_plan().get('total', 0))
                else:
                    msg = '今日安全简报：' + dp.weekly_report()['headline']
                self._plus_notify('Doro 定时汇报', msg)
        except Exception:
            pass
        # 竞品移植：AI 代理状态 / 网络防漏 / 隐私闭眼 / 活动采样
        try:
            pv = rivals.privacy_guard()
            now_s = bool(pv.get('sensitive'))
            if now_s != getattr(self, '_rival_sensitive', False):
                self._rival_sensitive = now_s
                if now_s:
                    self._rival_was_visible = self.isVisible()
                    if self._rival_was_visible:
                        self.hide()          # 只判窗口样式，不读密码内容
                elif getattr(self, '_rival_was_visible', False):
                    self.show()
            for item in rivals.rival_tick():
                name = {'agent': '代理提醒', 'network': '网络提醒',
                        'privacy': '隐私提醒'}.get(item['key'], '提醒')
                self._plus_notify('Doro ' + name, item['text'],
                                  item['level'] == 'warning')
        except Exception:
            pass

    def open_settings(self, tab=0):
        # v2.9.1：原来是 exec_() 模态窗口，Qt 会禁止同进程其他窗口接收输入，
        # 于是设置中心开着时风险告警卡的「我知道了」按钮点不动。改为非模态。
        dlg = getattr(self, 'settings_dialog', None)
        if dlg is not None and dlg.isVisible():
            dlg.raise_()
            dlg.activateWindow()
            if tab:
                try:
                    dlg.tabs.setCurrentIndex(int(tab))
                except Exception:
                    pass
            return
        dlg = setup_ui.SettingsDialog(CFG, self.apply_settings, self, tab)
        self.settings_dialog = dlg

        def _on_finished(_result):
            if getattr(dlg, 'uninstall_requested', False):
                self.finish_uninstall()
            if getattr(self, 'settings_dialog', None) is dlg:
                self.settings_dialog = None
            dlg.deleteLater()

        dlg.finished.connect(_on_finished)
        dlg.show()

    # ---------- 联网更新（v2.8）：后台检查 / 下载，不阻塞桌宠 ----------
    def check_update(self, _checked=False, manual=True):
        """托盘入口与启动静默检查共用。只拉清单，不下载、不执行任何内容。"""
        if not CFG.get('upd_enabled', True):
            if manual:
                self.tray.showMessage('联网更新未开启', '可在设置中心「关于」页打开。',
                                      QSystemTrayIcon.Information, 2500)
            return
        if self._upd_thread is not None and self._upd_thread.isRunning():
            return
        url = str(CFG.get('upd_url') or '').strip()
        if not url:
            if manual:
                self.tray.showMessage('还没设置更新源',
                                      '在设置中心「关于」页填入 HTTPS 更新清单地址即可。',
                                      QSystemTrayIcon.Information, 3500)
            return
        today = time.strftime('%Y-%m-%d')
        if not manual and CFG.get('upd_last_check') == today:
            return
        if manual:
            self.last_active = time.time()
            self.bubble.append_status('🔄 正在检查更新…')
        worker = setup_ui.UpdateWorker('check', CFG)
        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        # 绑到主线程对象的方法，跨线程信号会排队到 GUI 线程再执行。
        worker.finished.connect(self._on_update_checked)
        thread.finished.connect(worker.deleteLater)
        self._upd_manual = bool(manual)
        self._upd_thread = thread
        thread.start()

    def _on_update_checked(self, res):
        thread = self._upd_thread
        manual = bool(getattr(self, '_upd_manual', True))
        start_download = None
        try:
            CFG['upd_last_check'] = time.strftime('%Y-%m-%d')
            try:
                cm.save_config(CFG)
            except Exception:
                pass
            if res.get('ok') and res.get('available'):
                if int(CFG.get('upd_ignore_code') or 0) == int(res.get('version_code') or 0):
                    return
                msg = '发现新版本 v%s · %s' % (res.get('version', ''),
                                              res.get('notes', '') or '点托盘「检查更新」查看')
                self.tray.showMessage('Doro 有新版本 🎉', msg,
                                      QSystemTrayIcon.Information, 5000)
                if manual:
                    self.bubble.append_status('🎉 ' + msg)
                if CFG.get('upd_auto_download') and not upd.pending():
                    start_download = res
            elif manual:
                msg = ('已是最新版本（v%s）。' % upd.CURRENT_VERSION if res.get('ok')
                       else '检查失败：' + res.get('error', '未知错误'))
                self.tray.showMessage('Doro 更新检查', msg,
                                      QSystemTrayIcon.Information, 3500)
                self.bubble.append_status(msg[:160])
        except Exception as e:
            self._log_err('update_checked', e)
        finally:
            if thread is not None:
                thread.quit()
            if self._upd_thread is thread:
                self._upd_thread = None
        if start_download:
            self._start_update_download(start_download)

    def _start_update_download(self, info):
        if self._upd_thread is not None and self._upd_thread.isRunning():
            return
        worker = setup_ui.UpdateWorker('download', CFG, info=info)
        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_update_downloaded)
        thread.finished.connect(worker.deleteLater)
        self._upd_thread = thread
        self.bubble.append_status('⬇ 正在下载新版，完成后下次启动生效…')
        thread.start()

    def _on_update_downloaded(self, res):
        thread = self._upd_thread
        try:
            if res.get('ok'):
                msg = ('已下载 v%s。请从托盘图标 →「退出」，'
                       '再双击 DoroPet.exe 即可用上新版。' % res.get('version', ''))
                self.tray.showMessage('Doro 更新已就绪', msg,
                                      QSystemTrayIcon.Information, 4500)
                self.bubble.append_status('✅ ' + msg)
            else:
                self._log_err('update_download', Exception(res.get('error', '未知错误')))
                self.bubble.append_status('下载更新失败：' + res.get('error', '未知错误')[:120])
        finally:
            if thread is not None:
                thread.quit()
            if self._upd_thread is thread:
                self._upd_thread = None

    # ---- 一键卸载：确认对话框里已经把独立卸载器拉起来了，这里只负责收尾退出 ----
    def open_uninstall(self):
        dlg = setup_ui.UninstallDialog(self)
        if dlg.exec_() == QDialog.Accepted and dlg.launched:
            self.finish_uninstall()

    def finish_uninstall(self):
        """让出 DoroPet.exe 的文件句柄，卸载器才能删掉整个目录"""
        try:
            self.voice.shutdown()
        except Exception:
            pass
        try:
            self.tray.hide()
        except Exception:
            pass
        QApplication.instance().quit()
        # 兜底：万一某个常驻线程卡住事件循环，1.5 秒后强制退出
        threading.Timer(1.5, lambda: os._exit(0)).start()

    def open_chat(self, seed=None):
        # 没配置大模型 API 时屏蔽对话功能，只当普通桌宠用：
        # 右键不弹聊天窗，只从托盘气泡提示一次怎么开。
        if not llm_client.configured(CFG):
            self._hint_no_api()
            return
        self.bubble.popup(seed)

    def set_muted(self, m):
        """托盘「一键禁音」：TTS 播报 + Live2D 模型语音全部静音/恢复，状态持久化"""
        m = bool(m)
        CFG['mute_all'] = m
        try:
            self.a_mute.blockSignals(True)      # 双向同步菜单勾选，避免递归
            self.a_mute.setChecked(m)
            self.a_mute.blockSignals(False)
        except Exception:
            pass
        try:
            cm.save_config(CFG)
        except Exception:
            pass
        self.speaker.enabled = not m
        if m:                      # 静音瞬间把正在播的也停掉
            try:
                if HAS_QTMEDIA:
                    self.player.stop()
            except Exception:
                pass
            self.model_voice.stop()
        try:
            self.tray.showMessage(
                '一键禁音已开启 🔇' if m else '已解除禁音 🔊',
                'Doro 不再发出任何声音（TTS 播报、模型语音都已静音）。' if m else
                '语音播报与模型语音已恢复。',
                QSystemTrayIcon.Information, 2500)
        except Exception:
            pass

    def _maybe_remind_api(self):
        """没配 API 时每天托盘提醒一次；用户在设置里可关闭提醒"""
        if not CFG.get('api_remind', True):
            return
        if llm_client.configured(CFG):
            return
        today = time.strftime('%Y-%m-%d')
        if CFG.get('api_remind_last', '') == today:
            return
        CFG['api_remind_last'] = today
        try:
            cm.save_config(CFG)
        except Exception:
            pass
        try:
            self.tray.messageClicked.connect(
                lambda: self.open_settings(tab=0), Qt.UniqueConnection)
            self.tray.showMessage(
                '对话功能还没开启',
                'Doro 目前只当普通桌宠用（检测/拦截/告警不受影响）。\n'
                '想聊天、让 Doro 解释风险：点这条气泡去配置 API。\n'
                '不想再看到提醒：托盘 → ⚙ 设置中心 → 外观与行为，'
                '取消勾选「没配 API 时每天提醒」。',
                QSystemTrayIcon.Information, 8000)
        except Exception:
            pass

    def _hint_no_api(self):
        """托盘气泡提示（60 秒内只提示一次，不打扰）"""
        now = time.time()
        if now - getattr(self, '_no_api_t', 0) < 60:
            return
        self._no_api_t = now
        try:
            self.tray.showMessage(
                '对话功能未开启',
                '还没配置大模型 API，暂时只当普通桌宠用。\n'
                '想聊天/解释风险：托盘图标 → ⚙ 设置中心 → 🤖 模型服务，填好即生效。',
                QSystemTrayIcon.Information, 5000)
        except Exception:
            pass

    # ---- 语音交互 ----
    def start_voice(self):
        self.last_active = time.time()
        # 语音对话同样依赖大模型 API：没配置就整体屏蔽（提示走托盘）
        if not llm_client.configured(CFG):
            self._hint_no_api()
            return
        if self.mode == 'peek':
            self.exit_peek()
        if self.mode == 'alert':    # 告警状态优先显示警示脸
            self.open_chat()
            return
        self.mode = 'listen'
        self.update()
        self.bubble.popup()
        self.voice.start()

    def _voice_status(self, text):
        if not self.bubble.isVisible():
            return                  # 窗被门禁关着就不硬拉出来
        self.bubble.append_status(text)

    def on_voice_text(self, text):
        self.mode = 'normal'
        self.update()
        if text and self.bubble.isVisible():
            # 识别结果只填进输入框，由用户确认/修改后再按 Enter 发送
            self.bubble.input.setText(text)
            self.bubble.input.setFocus()
            self.bubble.append_status('识别完成 ✅ 检查一下，按 Enter 发送（不会自动发出去）')

    def on_speak_file(self, path):
        if CFG.get('mute_all', False):
            return                  # 托盘一键禁音
        if not HAS_QTMEDIA:
            self.bubble.append_status('（本机缺 QtMultimedia 播放组件，语音播报不可用）')
            self.set_alert(False)
            return
        self.mode = 'talk'
        self.update()
        self.player.setMedia(QMediaContent(QUrl.fromLocalFile(path)))
        self.player.play()

    def on_media_status(self, status):
        if status == QMediaPlayer.EndOfMedia and self.mode == 'talk':
            self.set_alert(False)   # 播完恢复正常脸，并清除告警标志

    # ---- 站点学习：拖放 / 剪贴板 ----
    def _dropped_files(self, md):
        """拖进来的本地文件（存在的才算）。"""
        out = []
        for u in md.urls():
            try:
                if u.isLocalFile():
                    p = u.toLocalFile()
                    if p and os.path.exists(p):
                        out.append(p)
            except Exception:
                pass
        return out

    def dragEnterEvent(self, e):
        md = e.mimeData()
        if self._dropped_files(md):        # 拖的是文件：交给体检卡
            e.acceptProposedAction()
            return
        parts = []
        if md.hasUrls():
            parts += [u.toString() for u in md.urls()]
        if md.hasText():
            parts.append(md.text())
        if site_learning.extract_url('\n'.join(parts)):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        md = e.mimeData()
        if md.hasUrls() or md.hasText():
            e.acceptProposedAction()
        else:
            e.ignore()

    def dropEvent(self, e):
        md = e.mimeData()
        files = self._dropped_files(md)
        if files:
            e.acceptProposedAction()
            self.inspect_files(files)       # 查毒 + 解释文件里有什么
            return
        parts = []
        if md.hasUrls():
            parts += [u.toString() for u in md.urls()]
        if md.hasText():
            parts.append(md.text())
        e.acceptProposedAction()
        self.analyze_text('\n'.join(parts))

    def inspect_files(self, paths):
        """把文件交给 Doro 体检（拖进来 / 托盘选文件 / 对话指令都走这里）。"""
        paths = [p for p in (paths or []) if p and os.path.exists(p)]
        if not paths:
            return
        self.last_active = time.time()
        if self.mode == 'peek':
            self.exit_peek()
        self.file_card.show_files(paths)

    def pick_files_to_inspect(self):
        from PyQt5.QtWidgets import QFileDialog
        paths, _ = QFileDialog.getOpenFileNames(
            self, '选文件让 Doro 体检', os.path.expanduser('~'))
        if paths:
            self.inspect_files(paths)

    def open_file_hub(self, tab='search'):
        """打开文件管家（找文件 / 清理 / 标注 / 备忘录）。"""
        if self.file_hub is None:
            self.file_hub = file_ui.FileHub(self)
        self.file_hub.open_tab(tab)

    def open_assistant(self, seed=None):
        """右键 Doro：打开聊天框。

        没配大模型时也开——找文件 / 清理 / 标注 / 备忘这些本地功能不依赖 API，
        只是不能闲聊。托盘里的「打开聊天框」仍走 open_chat 的 API 门禁。
        """
        if not llm_client.configured(CFG):
            seed = seed or ('还没配置大模型 API，闲聊用不了；不过找文件、清理、'
                            '标注、备忘这些本地功能照常可用～')
        self.bubble.popup(seed)

    def check_memos(self):
        """到点的备忘：托盘提醒 + 聊天框里说一句（每条只提醒一次）。"""
        try:
            due = file_assistant.due_memos()
        except Exception:
            return
        for m in due:
            try:
                file_assistant.update_memo(m['id'], reminded=True)
            except Exception:
                pass
            try:
                self.tray.showMessage('📝 备忘提醒', m['text'],
                                      QSystemTrayIcon.Information, 6000)
            except Exception:
                pass
            try:
                if self.bubble.isVisible():
                    self.bubble._append_msg('doro', '⏰ 提醒你：「%s」' % m['text'])
            except Exception:
                pass

    def analyze_from_clipboard(self):
        """托盘入口：优先用剪贴板里的网址；没有就弹输入框让人粘一个"""
        self.last_active = time.time()
        try:
            txt = QApplication.clipboard().text().strip()
        except Exception:
            txt = ''
        if not site_learning.extract_url(txt):
            url, ok = QInputDialog.getText(
                None, 'Doro 站点分析',
                '把网址粘进来（也可以直接从浏览器地址栏拖给 Doro）：')
            if not ok or not str(url).strip():
                return
            txt = str(url)
        self.analyze_text(txt)

    def analyze_text(self, raw):
        self.last_active = time.time()
        if not CFG.get('site_learn_enabled', True):
            try:
                self.tray.showMessage(
                    '站点学习已关闭',
                    '托盘 → ⚙ 设置中心 → 🧠 站点学习，可以重新开启。',
                    QSystemTrayIcon.Information, 3500)
            except Exception:
                pass
            return
        if self.mode == 'peek':
            self.exit_peek()
        self.site_card.analyze(raw)

    def on_alert(self, data):
        self.last_active = time.time()
        url = data.get('url', '')
        # 演示链路：真实规则打分 + 真实告警卡，但不读不写用户的站点记忆
        if data.get('demo'):
            if self.mode == 'peek':
                self.exit_peek()
            self.alert_card.show_alert(data)
            return
        # 用户在这个域名上选过「继续访问」→ 以后只弹轻量小窗，不弹完整告警卡
        if site_learning.soft_mode(CFG, url):
            site_learning.note_hit(CFG, url)
            self.mini_hint.show_hint(
                data, site_learning.memory(CFG).get(site_learning.host_of(url)) or {})
            return
        if self.mode == 'peek':
            self.exit_peek()
        self.alert_card.show_alert(data)

# ---------------- 主入口 ----------------
def main():
    # ---- 打包模式的语音识别子进程入口（exe 带参数重新拉起自己）----
    if '--whisper-worker' in sys.argv:
        import whisper_worker
        whisper_worker.main()
        return

    # ---- 崩溃可追溯：pythonw 启动时没有控制台，把错误写进 doro_crash.log ----
    import faulthandler
    _log = open(os.path.join(BASE, 'doro_crash.log'), 'a', encoding='utf-8')
    faulthandler.enable(_log)

    def _hook(t, v, tb):
        import traceback
        _log.write('\n===== %s =====\n' % time.strftime('%Y-%m-%d %H:%M:%S'))
        traceback.print_exception(t, v, tb, file=_log)
        _log.flush()
    sys.excepthook = _hook

    # ---- 开机自启的延迟参数（避免开机瞬间抢资源）----
    if '--startup-delay' in sys.argv:
        try:
            i = sys.argv.index('--startup-delay')
            time.sleep(max(0, min(120, int(sys.argv[i + 1]))))
        except Exception:
            pass

    # ---- 模型安全探针：--l2d-probe <model3.json>
    # 在一次性子进程里用真实 GL 窗口完整加载模型（含随机动作），
    # 损坏的模型只崩探针不崩主程序；返回码 0=安全渲染。
    if '--l2d-probe' in sys.argv:
        i = sys.argv.index('--l2d-probe')
        try:
            m3 = sys.argv[i + 1]
        except Exception:
            m3 = ''
        if not m3 or not os.path.isfile(m3):
            os._exit(5)
        try:
            from PyQt5.QtOpenGL import QGLWidget, QGLFormat
            if not live2d_view.available():
                os._exit(3)
            QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, False)
            probe_app = QApplication(sys.argv[:1])
            host = QGLWidget(QGLFormat())
            host.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint)
            host.move(-32000, -32000)         # 屏幕外，不闪任务栏
            host.resize(live2d_view.W, live2d_view.H)
            host.show()
            host.makeCurrent()
            if not host.context().isValid():
                os._exit(4)
            import live2d as _l2d
            _l2d.init()
            _l2d.glInit()
            m = _l2d.Model()
            m.LoadModelJson(m3)
            m.Resize(live2d_view.W, live2d_view.H)
            try:
                m.SetAutoBreath(True)
                m.SetAutoBlink(True)
            except Exception:
                pass
            for _ in range(8):
                m.Update()
                m.Draw()
            try:
                m.StartRandomMotion()
                for _ in range(8):
                    m.Update()
                    m.Draw()
            except Exception:
                pass
            probe_app.processEvents()
            os._exit(0)
        except Exception:
            os._exit(2)

    # 高 DPI 屏（125%/150% 缩放）下让 Qt 自己按 devicePixelRatio 放大，
    # 否则界面字体按物理像素画，在缩放屏上会显得特别小。
    try:
        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
        QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    except Exception:
        pass
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    setup_ui.set_ui_scale(float(CFG.get('ui_scale', 1.0) or 1.0), apply=False)

    # ---- 启动环境自检：缺插件自动补、配置损坏自动重建 ----
    startup_msgs = []
    if CFG.get('auto_check_plugin', True):
        try:
            actions, warns = env_doctor.startup_check(CFG)
            startup_msgs += actions
            startup_msgs += ['⚠ ' + w['detail'] for w in warns]
        except Exception as e:
            startup_msgs.append(f'环境自检异常：{e}')
    # 把本机接口 token 同步进已安装的插件副本（老用户升级后无需重装插件也能带上）
    try:
        cm.sync_extension_token()
    except Exception:
        pass

    # ---- 单实例保护：只有确认端口上是「另一只真的 Doro」才退出 ----
    # v2.9.8 修复：原来只要端口能连上（connect_ex==0）就当成已有实例直接退出，
    # 于是任何占用 18777 的程序、残留的半死进程、甚至本机别的测试服务，
    # 都会让用户刚双击就"闪退/无反应"，被误读成"应用占用异常"。
    # 现在改为 HTTP /ping 校验：只有明确返回 doro-alive 才算真的有另一只在跑；
    # 端口被别的程序占住不拦启动，交给 start_listener 内部吞掉 OSError，
    # 顶多收不到插件告警，而不是整个程序打不开。
    import socket
    import urllib.request
    _port = int(CFG['alert_port'])
    _peer_is_doro = False
    try:
        with urllib.request.urlopen(
                f'http://127.0.0.1:{_port}/ping', timeout=0.6) as _resp:
            _peer_is_doro = 'doro-alive' in _resp.read().decode('utf-8', 'replace')
    except Exception:
        _peer_is_doro = False
    if _peer_is_doro:
        # 若上次更新已经把 exe 换成新版、但旧进程还驻留在托盘，
        # 这里必须说清楚"要完全退出再打开"，否则用户以为更新没生效。
        if upd.can_rollback():
            print('Doro 已经在运行；检测到刚更新过，请从托盘退出后重新打开。')
            QMessageBox.information(
                None, 'Doro 已在运行',
                '检测到刚更新过，但旧的 Doro 还在后台运行。\n'
                '请先从屏幕右下角托盘图标 →「退出」，再重新打开，新版才会生效。')
        else:
            print('Doro 已经在运行，不重复启动。')
            QMessageBox.information(
                None, 'Doro 已在运行',
                'Doro 已经在后台运行了，不用重复打开。\n'
                '它在屏幕右下角的托盘图标里，点一下就能找到。')
        return

    # ---- 联网更新（v2.8.2）：上次下载好的新版在这里才真正替换 exe ----
    # 关键：替换磁盘 exe 后，当前进程加载的还是旧代码。必须拉起新 exe 并退出，
    # 否则"关于"页仍显示旧版本号、检查更新仍按旧版本判断，看起来像更新没生效。
    _relaunch = False
    try:
        _applied = upd.apply_pending()
        if _applied.get('ok'):
            _relaunch = True
            startup_msgs.append('🆕 已安装新版 v' + upd.CURRENT_VERSION +
                                '，正在重新打开…')
    except Exception as e:
        startup_msgs.append('⚠ 更新安装异常：%s' % str(e)[:80])

    if _relaunch and getattr(sys, 'frozen', False):
        import subprocess
        _exe = sys.executable
        try:
            # 旧的 exe 已被替换为新版；重新拉起自己，让新代码真正跑起来。
            subprocess.Popen([_exe] + sys.argv[1:], cwd=os.path.dirname(_exe))
        except Exception as e:
            # 拉起失败也不要让用户卡在旧版本：提示完全退出后手动重开。
            QMessageBox.information(
                None, 'Doro 更新已安装',
                '新版已安装到磁盘，但自动重新打开失败（%s）。\n'
                '请从托盘图标 →「退出」，然后重新双击 DoroPet.exe。' % str(e)[:80])
        return

    threading.Thread(target=start_listener, args=(CFG['alert_port'],), daemon=True).start()
    pet = Pet()
    if not CFG.get('start_minimized', False):
        pet.show()
    pet.voice.warm()          # 后台预热语音识别引擎（按下麦克风立刻能录）
    app.aboutToQuit.connect(pet.voice.shutdown)   # 退出时收掉识别子进程

    # ---- 首次启动设置向导（可跳过，之后托盘里随时能重开）----
    if not CFG.get('setup_done', False):
        QTimer.singleShot(700, lambda: _run_setup_wizard(pet))
    if startup_msgs:
        QTimer.singleShot(1100, lambda: pet.bubble.append_status(
            '🩺 环境自检：' + '；'.join(startup_msgs[:3])))
    if CFG.get('upd_enabled', True) and CFG.get('upd_check_on_start', True):
        QTimer.singleShot(9000, lambda: pet.check_update(manual=False))
    sys.exit(app.exec_())


def _run_setup_wizard(pet):
    try:
        w = setup_ui.SetupWizard(CFG)
        w.exec_()
        pet.apply_settings()
    except Exception as e:
        pet._log_err('SetupWizard', e)


if __name__ == '__main__':
    # 对标同类项目的 CLI：`python doro_pet.py --status --json`，不启动桌宠界面
    if '--status' in sys.argv and '--json' in sys.argv:
        try:
            try:
                sys.stdout.reconfigure(encoding='utf-8')   # Windows GBK 控制台不乱码
            except Exception:
                pass
            print(json.dumps(rivals.status_json(), ensure_ascii=False))
        except Exception as e:
            print(json.dumps({'error': str(e)}, ensure_ascii=False))
    else:
        main()
