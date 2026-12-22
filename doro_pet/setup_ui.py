# -*- coding: utf-8 -*-
"""首次启动向导 + 设置中心（模型服务 / 外观行为 / 浏览器插件 / 关于）

不 import doro_pet，避免循环依赖：调用方传入 cfg(dict) 与 on_apply 回调。
"""
import os
import shutil
import subprocess
import threading
import html as _html
import re as _re

from PyQt5.QtCore import Qt, pyqtSignal, QObject, QTimer, QThread
from PyQt5.QtGui import QPixmap, QFont
from PyQt5.QtWidgets import (QWidget, QDialog, QLabel, QLineEdit, QPushButton,
                             QVBoxLayout, QHBoxLayout, QGridLayout, QFormLayout,
                             QComboBox, QCheckBox, QSpinBox, QTabWidget,
                             QDialogButtonBox, QMessageBox, QApplication,
                             QWizard, QWizardPage, QGroupBox, QSizePolicy,
                             QFileDialog, QTextBrowser, QDoubleSpinBox,
                             QListWidget, QListWidgetItem, QScrollArea)

import config_manager as cm
import llm_client
import live2d_view
import live2d_audio
import lpk_import
import env_doctor
import uninstall
import site_learning
import sys_guard
import task_agent
import update_client as upd
try:
    import edge_ext
except Exception:            # 旧包没有这个模块时，插件页退回老流程
    edge_ext = None
try:
    import plugin_market as pm
except Exception:            # 插件市场模块缺失时不拖垮设置中心
    pm = None

PINK = '#E074A0'
DEEP = '#C05B87'

# ---- 界面缩放：所有字号都由 F() 换算，切换缩放时连已打开的窗口一起刷新 ----
_UI_SCALE = 1.0
UI_SCALES = [('100%（标准）', 1.0), ('125%（推荐，字更大）', 1.25),
             ('150%', 1.5), ('175%（超大）', 1.75)]


def F(px):
    """按当前缩放换算像素字号"""
    return max(9, int(round(px * _UI_SCALE)))


def ui_scale():
    return _UI_SCALE


class UpdateWorker(QObject):
    """后台检查 / 下载更新，不阻塞界面。结果用信号回主线程。"""

    finished = pyqtSignal(dict)
    progress = pyqtSignal(int, int)

    def __init__(self, mode, cfg, info=None, allow_file=False):
        super().__init__()
        self.mode = mode
        self.cfg = dict(cfg or {})
        self.info = dict(info or {})
        self.allow_file = bool(allow_file)

    def run(self):
        res = {'ok': False, 'mode': self.mode, 'error': ''}
        try:
            if self.mode == 'download':
                path = upd.download(
                    self.info.get('exe_url', ''), self.info.get('sha256', ''),
                    int(self.info.get('size') or 0),
                    progress=lambda d, t: self.progress.emit(d, t),
                    allow_file=self.allow_file)
                res.update({'ok': True, 'path': path,
                            'version': self.info.get('version', ''),
                            'msg': '新版已下载。请从托盘退出 Doro 后重新打开，'
                                   '启动时会自动安装并重新拉起新版'})
            else:
                res.update(upd.check(self.cfg.get('upd_url', ''),
                                     allow_file=self.allow_file))
                res['mode'] = 'check'
        except Exception as e:
            res['error'] = str(e)[:200]
        self.finished.emit(res)


STYLE_TMPL = """
QDialog, QWizard { background:#FFF8FB; }
QWizardPage { background:#FFF8FB; }
QLabel { color:#3C4655; font-size:%(base)dpx; border:none; }
QCheckBox { color:#3C4655; font-size:%(base)dpx; spacing:8px; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    border:1px solid #F2BBD1; border-radius:9px; padding:10px 13px;
    font-size:%(base)dpx; background:white; color:#3C4655; selection-background-color:#FFC9DE;
}
QLineEdit:focus, QComboBox:focus { border:1px solid %(pink)s; }
QComboBox::drop-down { border:none; width:26px; }
QPushButton {
    background:%(pink)s; color:white; border:none; border-radius:9px;
    padding:11px 22px; font-size:%(base)dpx; font-weight:bold;
}
QPushButton:hover { background:%(deep)s; }
QPushButton:disabled { background:#E9C9D7; }
QPushButton#ghost {
    background:white; color:%(deep)s; border:1px solid #F2BBD1; font-weight:normal;
}
QPushButton#ghost:hover { background:#FFEAF2; }
QTabWidget::pane { border:1px solid #F6D6E4; border-radius:12px; background:white; top:-1px; }
QTabBar::tab {
    background:#FDECF3; color:#8A6074; padding:9px 13px; font-size:%(small)dpx;
    border-top-left-radius:9px; border-top-right-radius:9px; margin-right:2px;
}
QTabBar::tab:selected { background:white; color:%(deep)s; font-weight:bold; }
/* 列表项必须显式给字号与行高，否则字体被放大后行高不跟随 → 文字重叠（v2.8.1 修复） */
QListWidget, QListView {
    font-size:%(base)dpx; background:white; color:#3C4655;
    border:1px solid #F2BBD1; border-radius:9px; padding:4px 6px;
}
QListWidget::item, QListView::item { min-height:%(item)dpx; padding:4px 6px; }
QListWidget::item:selected, QListView::item:selected {
    background:#FFC9DE; color:#3C4655;
}
QScrollArea { border:none; background:white; }
QScrollArea > QWidget > QWidget { background:white; }
QScrollBar:vertical { width:10px; background:transparent; margin:2px; }
QScrollBar::handle:vertical { background:#E8A8C2; border-radius:5px; min-height:24px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }
QGroupBox { border:1px solid #F6D6E4; border-radius:12px; margin-top:18px;
            padding:20px 18px 14px 18px; font-size:%(base)dpx; color:#8A6074; }
QGroupBox::title { subcontrol-origin:margin; left:14px; padding:0 6px; }
QLabel#hint { color:#8A8F98; font-size:%(small)dpx; border:none; }
QLabel#section { color:%(deep)s; font-size:%(sect)dpx; font-weight:bold; border:none; }
"""


def build_style(scale=None):
    s = _UI_SCALE if scale is None else float(scale)
    f = lambda n: max(9, int(round(n * s)))
    return STYLE_TMPL % {'pink': PINK, 'deep': DEEP,
                         'base': f(16), 'small': f(14), 'sect': f(19),
                         'item': f(26)}


STYLE = build_style()


def set_ui_scale(scale, apply=True):
    """改整体缩放；apply=True 时把已经打开的窗口也一起刷新（下拉切换即时生效）"""
    global _UI_SCALE, STYLE
    try:
        s = float(scale)
    except Exception:
        s = 1.0
    s = max(0.9, min(2.0, s))
    old = _UI_SCALE
    _UI_SCALE = s
    STYLE = build_style()
    app = QApplication.instance()
    if app is None:
        return s
    app.setStyleSheet(STYLE)
    if not apply or abs(old - s) < 0.001:
        return s
    ratio = s / old
    pat = _re.compile(r'font-size:\s*(\d+)px')
    for top in app.topLevelWidgets():
        try:
            if isinstance(top, (QDialog, QWizard)):
                top.setStyleSheet(STYLE)
            for c in [top] + top.findChildren(QWidget):
                ss = c.styleSheet()
                if ss and 'font-size:' in ss:
                    c.setStyleSheet(pat.sub(
                        lambda m: 'font-size:%dpx' % max(
                            9, int(round(int(m.group(1)) * ratio))), ss))
            top.style().unpolish(top)
            top.style().polish(top)
        except Exception:
            pass
    return s


def _prepare_window(win, cfg=None, key='ui_geometry', base_w=1180, base_h=860):
    """去掉没用的「?」、加最大化按钮、按屏幕自适应并恢复上次窗口大小"""
    win.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
    win.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
    try:
        win.setSizeGripEnabled(True)
    except Exception:
        pass
    try:
        scr = QApplication.desktop().availableGeometry()
        w = max(760, min(base_w, int(scr.width() * 0.88)))
        h = max(540, min(base_h, int(scr.height() * 0.88)))
        win.resize(w, h)
        geo = (cfg or {}).get(key)
        if isinstance(geo, (list, tuple)) and len(geo) == 4:
            x, y, gw, gh = [int(v) for v in geo]
            if (640 <= gw <= scr.width() + 200 and 420 <= gh <= scr.height() + 200
                    and x + gw > scr.left() + 80 and x < scr.right() - 80):
                win.setGeometry(x, y, gw, gh)
                return
        win.move(scr.center().x() - w // 2, scr.center().y() - h // 2)
    except Exception:
        pass


def _remember_window(win, cfg, key='ui_geometry'):
    if cfg is None:
        return
    try:
        g = win.geometry()
        cfg[key] = [g.x(), g.y(), g.width(), g.height()]
    except Exception:
        pass


def _title(text, size=26, color=DEEP):
    l = QLabel(text)
    l.setObjectName('title')
    f = QFont(); f.setPointSize(max(10, int(round(size * _UI_SCALE)))); f.setBold(True)
    l.setFont(f)
    l.setStyleSheet(f'color:{color}; font-size:{F(size)}px; font-weight:bold; border:none;')
    return l


def _hint(text):
    l = QLabel(text)
    l.setObjectName('hint')
    l.setWordWrap(True)
    l.setStyleSheet(f'color:#8A8F98; font-size:{F(14)}px; border:none;')
    return l


def _section(text):
    l = QLabel(text)
    l.setObjectName('section')
    l.setStyleSheet(f'color:{DEEP}; font-size:{F(19)}px; font-weight:bold; border:none;')
    return l


# ---------------------------------------------------------------- 插件安装
def extension_installed():
    return os.path.exists(os.path.join(cm.EXTENSION_DST, 'manifest.json'))


def install_extension():
    """把 exe 内置的插件复制到用户目录（可写、不会被升级覆盖）"""
    src, dst = cm.EXTENSION_SRC, cm.EXTENSION_DST
    if not os.path.exists(os.path.join(src, 'manifest.json')):
        return None, '内置插件目录缺失，请检查安装包是否完整'
    try:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        # 目录已存在时先清掉旧版本，避免残留文件
        if os.path.isdir(dst):
            shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src, dst)
        cm.sync_extension_token(dst)      # 顺手把本机接口令牌写进插件副本
        return dst, None
    except Exception as e:
        return None, f'复制失败：{e}'


def open_extensions_page(browser='edge'):
    """打开浏览器扩展页，并尽量把浏览器窗口切到最前面。

    v2.9.8：以前用 cmd /c start，浏览器已开着时只是丢个标签页过去，
    窗口不一定被激活，加上向导/设置窗口当时是置顶的，用户就看到
    "点了半天浏览器还在后面"。现在优先用浏览器绝对路径直接拉起，
    让 Windows 正常把它激活到前台；找不到路径再退回 start。
    """
    page = 'edge://extensions' if browser == 'edge' else 'chrome://extensions'
    # 先在常见安装位置找浏览器绝对路径，找到就直接拉起（能正常激活到前台）
    candidates = []
    if browser == 'edge':
        candidates = [
            os.path.expandvars(r'%PROGRAMFILES(X86)%Microsoft\Edge\Application\msedge.exe'),
            os.path.expandvars(r'%PROGRAMFILES%Microsoft\Edge\Application\msedge.exe'),
            os.path.expandvars(r'%LOCALAPPDATA%Microsoft\Edge\Application\msedge.exe'),
        ]
    else:
        candidates = [
            os.path.expandvars(r'%PROGRAMFILES(X86)%Google\Chrome\Application\chrome.exe'),
            os.path.expandvars(r'%PROGRAMFILES%Google\Chrome\Application\chrome.exe'),
            os.path.expandvars(r'%LOCALAPPDATA%Google\Chrome\Application\chrome.exe'),
        ]
    for path in candidates:
        if path and os.path.isfile(path):
            try:
                subprocess.Popen([path, page])
                return True
            except Exception:
                pass
    # 兜底：cmd start（浏览器已运行时会开新标签，并通常激活其窗口）
    exe = 'msedge' if browser == 'edge' else 'chrome'
    try:
        subprocess.Popen(
            ['cmd', '/c', 'start', '', exe, page],
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return True
    except Exception:
        return False


def copy_plugin_path():
    QApplication.clipboard().setText(cm.EXTENSION_DST)


def plugin_status_text(port=18777):
    """把 edge_ext 的安装状态变成几行字；返回 (文字列表, 是否全部就绪)。"""
    if edge_ext is None:
        return ['这个版本没有安装检查模块。'], False
    try:
        st = edge_ext.install_state(port=int(port or 18777))
    except Exception as e:                       # noqa: BLE001
        return ['检查失败：%s' % e], False
    lines = [st['hint']]
    if st['installed']:
        lines.append('插件 ID：%s（v%s，配置：%s）'
                     % (st['id'], st['version'] or '?', st['profile']))
    lines.append('开发人员模式：%s' % ('已打开' if st['dev_mode'] else '未打开'))
    lines.append('插件 ↔ Doro 连接：%s' % ('正常' if st['link_ok'] else '不通'))
    return lines, bool(st['installed'] and st['enabled'] and st['link_ok'])


def turn_on_dev_mode():
    """Edge 完全关着才写配置。返回 (成功与否, 说明文字)。"""
    if edge_ext is None:
        return False, '这个版本没有自动开关模块，请手动打开「开发人员模式」。'
    try:
        if edge_ext.edge_running():
            return False, ('Edge 还在运行，写进去的设置会被它退出时覆盖。\n\n'
                           '请先关掉所有 Edge 窗口；Edge 默认会在后台留进程，'
                           '在任务管理器里确认没有 msedge.exe 再点一次'
                           '（或在 Edge 设置里关掉「关闭浏览器后继续运行后台扩展和应用」）。')
        changed, errors = edge_ext.enable_dev_mode()
    except Exception as e:                       # noqa: BLE001
        return False, '操作失败：%s' % e
    if not changed and errors:
        return False, '没写进去：%s' % errors[0][1]
    n_on = sum(1 for _p, st in changed if st == 'on')
    n_already = sum(1 for _p, st in changed if st == 'already')
    return True, ('已打开「开发人员模式」（%d 个配置新打开，%d 个本来就是开的）。\n'
                  '现在回到扩展页点「加载解压缩的扩展」就行。' % (n_on, n_already))


class _MarketSignals(QObject):
    """插件市场后台刷新目录的结果（跨线程回到主线程）。"""
    loaded = pyqtSignal(object, str)      # (entries 或 None, 错误文本)


# ---------------------------------------------------------------- 模型配置组件
class _TestSignals(QObject):
    done = pyqtSignal(bool, str)


class ModelPanel(QWidget):
    """设置页与向导共用的模型服务配置块"""

    def __init__(self, cfg, compact=False):
        super().__init__()
        self.cfg = cfg
        self.signals = _TestSignals()
        self.signals.done.connect(self._on_test_done)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(16)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        form.setSpacing(12)
        self.cb_provider = QComboBox()
        for pid in llm_client.PROVIDER_ORDER:
            self.cb_provider.addItem(llm_client.provider_info(pid)[0], pid)
        form.addRow('服务商', self.cb_provider)

        self.ed_base = QLineEdit()
        self.ed_base.setPlaceholderText('https://.../v1/chat/completions')
        form.addRow('Base URL', self.ed_base)

        self.ed_model = QLineEdit()
        self.ed_model.setPlaceholderText('模型名，如 MiniMax-M3.1-Flash / deepseek-chat')
        form.addRow('模型名', self.ed_model)

        key_row = QHBoxLayout()
        key_row.setSpacing(8)
        self.ed_key = QLineEdit()
        self.ed_key.setEchoMode(QLineEdit.Password)
        self.ed_key.setPlaceholderText('粘贴你的 API Key（本机加密保存）')
        self.c_show = QCheckBox('显示')
        self.c_show.setFixedWidth(58)
        self.c_show.toggled.connect(
            lambda on: self.ed_key.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
        key_row.addWidget(self.ed_key, 1); key_row.addWidget(self.c_show)
        kw = QWidget(); kw.setLayout(key_row); kw.setContentsMargins(0, 0, 0, 0)
        form.addRow('API Key', kw)
        lay.addLayout(form)

        self.l_note = QLabel('')
        self.l_note.setWordWrap(True)
        self.l_note.setStyleSheet(f'color:#8A6074; font-size:{F(14)}px; border:none;')
        lay.addWidget(self.l_note)

        self.l_keyinfo = QLabel('')
        self.l_keyinfo.setWordWrap(True)
        self.l_keyinfo.setStyleSheet(f'color:#8A8F98; font-size:{F(14)}px; border:none;')
        lay.addWidget(self.l_keyinfo)

        if not compact:
            adv = QHBoxLayout()
            adv.addWidget(QLabel('超时'))
            self.sp_timeout = QSpinBox()
            self.sp_timeout.setRange(5, 180)
            self.sp_timeout.setSuffix(' 秒')
            self.sp_timeout.setFixedWidth(90)
            adv.addWidget(self.sp_timeout)
            self.c_audit = QCheckBox('启用大模型语义复核（规则盲区的混淆载荷交给 AI 判定）')
            adv.addWidget(self.c_audit, 1)
            lay.addLayout(adv)
        else:
            self.sp_timeout = None
            self.c_audit = None

        row = QHBoxLayout()
        self.btn_test = QPushButton('测试连接')
        self.btn_test.setObjectName('ghost')
        self.btn_test.clicked.connect(self.test_connection)
        row.addWidget(self.btn_test)
        self.l_test = QLabel('')
        self.l_test.setWordWrap(True)
        self.l_test.setStyleSheet(f'color:#8A8F98; font-size:{F(14)}px; border:none;')
        row.addWidget(self.l_test, 1)
        lay.addLayout(row)

        lay.addWidget(_hint(
            '支持任何 OpenAI 兼容端点：换一家只需改上面三项。API Key 用 Windows DPAPI 加密保存在本机，'
            '配置文件里看不到明文，也不会上传。'))
        self.cb_provider.currentIndexChanged.connect(self._on_provider_changed)
        self.load()

    def load(self):
        pid = self.cfg.get('provider') or 'none'
        idx = self.cb_provider.findData(pid)
        self.cb_provider.setCurrentIndex(idx if idx >= 0 else 0)
        self.ed_base.setText(self.cfg.get('base_url', ''))
        self.ed_model.setText(self.cfg.get('model', ''))
        self.ed_key.setText(cm.get_key(self.cfg))
        if self.sp_timeout:
            self.sp_timeout.setValue(int(self.cfg.get('timeout', 30) or 30))
        if self.c_audit:
            self.c_audit.setChecked(bool(self.cfg.get('enable_llm_audit', True)))
        k = cm.get_key(self.cfg)
        self.l_keyinfo.setText('当前已保存的 Key：' + cm.masked_key(self.cfg) if k else '尚未保存 API Key')
        self._refresh_note()

    def _on_provider_changed(self):
        pid = self.cb_provider.currentData()
        name, base, model, need_key, note, url = llm_client.provider_info(pid)
        # 切到具体服务商时自动填好端点与默认模型；空白占位/自定义保留已填内容
        if pid not in ('custom', 'none'):
            self.ed_base.setText(base)
            self.ed_model.setText(model)
        self.ed_key.setPlaceholderText('本地模型可留空' if not need_key else '粘贴你的 API Key（本机加密保存）')
        self._refresh_note()

    def _refresh_note(self):
        pid = self.cb_provider.currentData()
        name, base, model, need_key, note, url = llm_client.provider_info(pid)
        bits = []
        if note:
            bits.append(note)
        if url:
            bits.append(f'<a href="{url}" style="color:{DEEP}">去申请 API Key ↗</a>')
        if pid == 'custom':
            bits.append('把 WorkBuddy / 企业网关给你的 OpenAI 兼容 Base URL、模型名、Key 填进上面三项即可')
        if pid == 'none':
            bits.append('安装包不含任何人的 API Key，也不预置服务商；这里显示的全部是你本机自己保存的内容')
        self.l_note.setText('　·　'.join(bits))
        self.l_note.setOpenExternalLinks(True)

    def apply(self):
        self.cfg['provider'] = self.cb_provider.currentData()
        self.cfg['base_url'] = self.ed_base.text().strip()
        self.cfg['model'] = self.ed_model.text().strip()
        typed = self.ed_key.text()
        # 没改 Key 就不要重新加密：每次保存都重写密文会让 .prev 永远"看起来变了"，
        # 也让"配置是否被改动"的排查失去参照。
        if typed != cm.get_key(self.cfg):
            cm.set_key(self.cfg, typed)
        if self.sp_timeout:
            self.cfg['timeout'] = int(self.sp_timeout.value())
        if self.c_audit:
            self.cfg['enable_llm_audit'] = bool(self.c_audit.isChecked())

    def test_connection(self):
        self.apply()
        self.btn_test.setEnabled(False)
        self.l_test.setText('正在连接…')
        self.l_test.setStyleSheet(f'color:#8A8F98; font-size:{F(14)}px; border:none;')
        cfg = dict(self.cfg)

        def work():
            ok, msg = llm_client.test_connection(cfg)
            self.signals.done.emit(ok, msg)
        threading.Thread(target=work, daemon=True).start()

    def _on_test_done(self, ok, msg):
        self.btn_test.setEnabled(True)
        self.l_test.setText(('✅ ' if ok else '❌ ') + msg)
        self.l_test.setStyleSheet(
            f'color:{"#1a7f4b" if ok else "#C0392B"}; font-size:{F(14)}px; border:none;')


# ---------------------------------------------------------------- 一键卸载
class UninstallDialog(QDialog):
    """卸载确认：把「到底会删什么」全部摊开，个人数据默认保留。

    确认后启动独立卸载器（复制到 TEMP 再运行），主程序随即退出以释放文件。
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.launched = False
        self.setWindowTitle('卸载 Doro 智能安全桌宠')
        self.setMinimumSize(720, 520)
        self.setStyleSheet(STYLE)
        _prepare_window(self, base_w=940, base_h=740)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 22, 26, 18)
        lay.addWidget(_title('🗑 一键卸载'))
        lay.addWidget(_hint(
            '卸载器会先结束 Doro 进程，再清理下列内容；删完会弹结果提示。'
            '个人数据默认保留，以后重装还能接着用。'))

        rows = [
            '<table width="100%" cellspacing="0" cellpadding="7" '
            f'style="font-size:{F(14)}px; color:#3C4655;">',
            '<tr style="background:#FDECF3; color:#8A6074;">'
            '<td width="38%"><b>项目</b></td><td><b>位置 / 说明</b></td></tr>',
        ]
        for i, (label, path) in enumerate(uninstall.plan()):
            bg = '#FFFFFF' if i % 2 == 0 else '#FFF8FB'
            rows.append(
                '<tr style="background:%s;"><td>%s</td>'
                '<td style="color:#7A8492;">%s</td></tr>'
                % (bg, _html.escape(label), _html.escape(str(path))))
        rows.append('</table>')
        tb = QTextBrowser()
        tb.setHtml(''.join(rows))
        tb.setMinimumHeight(210)
        tb.setStyleSheet('border:1px solid #F6D6E4; border-radius:10px; '
                         f'background:white; font-size:{F(14)}px;')
        lay.addWidget(tb)

        lay.addWidget(_section('清理选项'))
        self.c_lnk = QCheckBox('删除桌面 / 开始菜单 / 启动里的 Doro 快捷方式')
        self.c_lnk.setChecked(True)
        self.c_ext = QCheckBox('删除浏览器插件副本（WebRiskGuard）')
        self.c_ext.setChecked(True)
        self.c_user = QCheckBox(
            '同时删除个人数据：设置、保存的 API Key、导入的 Live2D 模型'
            '（约 %s，不可恢复）' % uninstall.user_data_size_text())
        self.c_user.setChecked(False)
        self.c_edge = QCheckBox('卸载后打开 Edge 扩展页，方便我手动移除扩展')
        self.c_edge.setChecked(False)
        for c in (self.c_lnk, self.c_ext, self.c_user, self.c_edge):
            lay.addWidget(c)

        warn = QLabel(
            '⚠ 浏览器里已加载的扩展受浏览器安全限制，任何外部程序都不能代删。\n'
            '   卸载后请到 edge://extensions（或 chrome://extensions）手动点「移除」。')
        warn.setWordWrap(True)
        warn.setStyleSheet(f'color:#C0392B; font-size:{F(14)}px; border:none; '
                           'background:#FFF0F0; padding:10px; border-radius:8px;')
        lay.addWidget(warn)
        lay.addStretch(1)

        bb = QDialogButtonBox()
        bb.addButton('取消', QDialogButtonBox.RejectRole)
        btn = bb.addButton('🗑 确认卸载并退出', QDialogButtonBox.AcceptRole)
        btn.setStyleSheet('background:#C0392B; color:white; border:none; '
                          'border-radius:9px; padding:11px 22px; font-weight:bold;')
        btn.setMinimumWidth(210)
        bb.accepted.connect(self._do_uninstall)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _do_uninstall(self):
        personal = ('连同个人配置、API Key、Live2D 模型一起删除（不可恢复）'
                    if self.c_user.isChecked() else '个人配置与模型会保留')
        ret = QMessageBox.warning(
            self, '最后确认',
            '确定要卸载 Doro 智能安全桌宠吗？\n\n'
            '· 整个安装目录会被删除，程序立即退出\n'
            '· 开机自启、进程、快捷方式、插件副本会按上面的勾选清理\n'
            '· ' + personal + '\n\n'
            '卸载完成后会弹出结果提示；浏览器扩展需要你到扩展页手动移除。',
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ret != QMessageBox.Yes:
            return
        ok, info = uninstall.launch(
            remove_user=self.c_user.isChecked(),
            remove_ext=self.c_ext.isChecked(),
            remove_lnk=self.c_lnk.isChecked(),
            open_extensions=self.c_edge.isChecked(),
            wait_pid=os.getpid(),
        )
        if not ok:
            QMessageBox.warning(self, '无法卸载', info)
            return
        self.launched = True
        self.accept()


# ---------------------------------------------------------------- 设置中心
class SettingsDialog(QDialog):
    def __init__(self, cfg, on_apply=None, parent=None, tab=0):
        super().__init__(parent)
        self.cfg = cfg
        self.on_apply = on_apply
        self.uninstall_requested = False
        self.setWindowTitle('Doro 设置中心')
        # 不置顶：设置窗口要能用 Alt+Tab / 点任务栏让位给浏览器去装插件。
        self.setMinimumSize(800, 560)
        self.setStyleSheet(STYLE)
        _prepare_window(self, cfg, base_w=1180, base_h=860)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 24, 26, 20)
        lay.addWidget(_title('⚙ Doro 设置中心'))
        lay.addWidget(_hint('所有设置自动记忆，下次启动依旧生效。'))

        self.tabs = QTabWidget()
        # 每个页签包一层滚动区：窗口被用户拖小/内容变多时改为纵向滚动，
        # 而不是把 QSpinBox/列表压成一条线、让文字互相覆盖（v2.8.1 修复）。
        # v2.9.1：11 个页签一次性全部构建要 1.5 秒（sounddevice 初始化 0.5 秒、
        # Qt 首次样式计算 0.6 秒），改成「用到才建」，打开设置中心不再卡住。
        self._tab_builders = {}
        self._built_tabs = set()
        # index -> True(整页构建成功) / False(构建失败，控件可能只建了一半)
        # 保存时只回写 True 的页；失败页保留用户原设置，防止「空控件把配置写成 0/None」
        self._tab_ok = {}

        def _page(make, title):
            idx = self.tabs.count()
            # 未访问的页只放一个空壳：连 11 个 QScrollArea 都别提前建，
            # 每个 setWidget 都会触发一次昂贵样式计算（实测 0.7 秒）。
            holder = QWidget()
            hlay = QVBoxLayout(holder)
            tip = QLabel('正在加载本页…')
            tip.setAlignment(Qt.AlignCenter)
            hlay.addWidget(tip)
            self.tabs.addTab(holder, title)
            self._tab_builders[idx] = make
            return idx

        _page(self._model_tab, '🤖 模型')
        _page(self._appearance_tab, '🎨 形象')
        _page(self._plugin_tab, '🛒 插件市场')
        _page(self._voice_tab, '🎤 语音')
        _page(self._behavior_tab, '🎀 外观')
        _page(self._startup_tab, '🚀 启动')
        _page(self._doctor_tab, '🩺 自检')
        _page(self._about_tab, 'ℹ 关于')
        _page(self._site_tab, '🧠 站点学习')
        _page(self._guard_tab, '🛡 主机监控')
        _page(self._task_tab, '🤖 任务与交互')
        self.tabs.setUsesScrollButtons(True)
        # 先让窗口画出来，再在下一个事件循环里建当前页；切页同理。
        self.tabs.currentChanged.connect(
            lambda i: QTimer.singleShot(0, lambda: self._ensure_tab(i)))
        self.tabs.setCurrentIndex(tab)
        self._ensure_tab(tab)
        lay.addWidget(self.tabs, 1)

        bb = QDialogButtonBox()
        bb.addButton('保存', QDialogButtonBox.AcceptRole)
        bb.addButton('取消', QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        for b in bb.buttons():
            b.setMinimumWidth(84)
        lay.addWidget(bb)

    def _ensure_tab(self, index):
        """首次切到某页时才构建其内容（懒加载，避免打开设置中心卡死）"""
        if index is None or index < 0 or index in self._built_tabs:
            return
        builder = self._tab_builders.get(index)
        if builder is None:
            return
        self._built_tabs.add(index)
        try:
            content = builder()
            holder = self.tabs.widget(index)
            if holder is not None and content is not None:
                lay = holder.layout()
                if lay is None:
                    lay = QVBoxLayout(holder)
                    lay.setContentsMargins(0, 0, 0, 0)
                while lay.count():
                    item = lay.takeAt(0)
                    old = item.widget()
                    if old is not None:
                        old.deleteLater()
                area = QScrollArea()
                area.setWidgetResizable(True)
                area.setFrameShape(0)
                area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
                # 必须用对象名限定作用域：裸写 background:white 会 cascading
                # 到内部按钮，把 QPushButton 的粉色背景冲成白色。
                area.viewport().setStyleSheet(
                    'QWidget#qt_scrollarea_viewport { background:white; }')
                area.setWidget(content)
                lay.addWidget(area)
                self._tab_ok[index] = True
        except Exception as e:
            # 单页构建失败不能拖垮整个设置中心；标记该页不可回写
            self._tab_ok[index] = False
            holder = self.tabs.widget(index)
            if holder is not None:
                tip = QLabel('本页加载失败：%s' % str(e)[:120])
                tip.setWordWrap(True)
                tip.setStyleSheet('color:#C0392B;')
                lay = holder.layout()
                if lay is None:
                    lay = QVBoxLayout(holder)
                while lay.count():
                    item = lay.takeAt(0)
                    old = item.widget()
                    if old is not None:
                        old.deleteLater()
                lay.addWidget(tip)

    def _ensure_all_tabs(self):
        """测试/批处理用：一次性构建全部页签（正常界面走懒加载）"""
        for i in sorted(self._tab_builders):
            self._ensure_tab(i)

    # -- 模型服务
    def _model_tab(self):
        w = QWidget(); lay = QVBoxLayout(w); lay.setContentsMargins(24, 22, 24, 18)
        lay.addWidget(_section('大模型服务（OpenAI 兼容）'))
        lay.addWidget(_hint('聊天问答、风险解释、语义复核都走这里。没配也能用规则检测与插件拦截。'))
        lay.addWidget(_hint(
            '🔒 发布版默认完全空白：不预置服务商、端点、模型名，也不含任何 API Key。'
            '下面若显示已保存的 Key，那是这台电脑上你自己填的，不会随安装包传给别人。'))
        self.model_panel = ModelPanel(self.cfg)
        lay.addWidget(self.model_panel)

        clean_row = QHBoxLayout()
        clean_row.setSpacing(12)
        b_clear = QPushButton('🧹 清除本机保存的 API Key')
        b_clear.setObjectName('ghost')
        b_clear.clicked.connect(self._clear_saved_key)
        clean_row.addWidget(b_clear)
        clean_row.addWidget(_hint('用于把本机恢复成出厂空白状态（不会影响外观、语音等偏好）。'), 1)
        lay.addLayout(clean_row)
        lay.addStretch(1)
        return w

    def _clear_saved_key(self):
        r = QMessageBox.question(
            self, '清除本机配置',
            '将清除本机保存的 API Key、服务商、Base URL 与模型名，恢复到发布版的空白默认。\n'
            '外观、语音、启动等偏好会保留。确定吗？',
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if r != QMessageBox.Yes:
            return
        try:
            cm.clear_model_settings(self.cfg)
            self.model_panel.load()
            if self.on_apply:
                self.on_apply()
            QMessageBox.information(self, '已清除', '本机模型配置已清空，安装包本身始终不含任何 Key。')
        except Exception as e:
            QMessageBox.warning(self, '清除失败', str(e))

    # -- 外观与行为
    def _behavior_tab(self):
        w = QWidget(); lay = QVBoxLayout(w); lay.setContentsMargins(24, 22, 24, 18)
        g = QGridLayout(); g.setVerticalSpacing(18); g.setHorizontalSpacing(16)
        r = 0
        g.addWidget(QLabel('Doro 大小'), r, 0)
        self.s_scale = QSliderH()
        self.s_scale.setValue(round(float(self.cfg.get('pet_scale', 1.0)) * 100))
        g.addWidget(self.s_scale, r, 1)
        self.l_scale = QLabel(f'{self.s_scale.value()}%'); self.l_scale.setFixedWidth(56)
        g.addWidget(self.l_scale, r, 2)
        self.s_scale.valueChanged.connect(lambda v: self.l_scale.setText(f'{v}%'))
        r += 1
        g.addWidget(QLabel('聊天字号'), r, 0)
        self.s_font = QSliderH(14, 32)
        self.s_font.setValue(int(self.cfg.get('chat_font', 20)))
        g.addWidget(self.s_font, r, 1)
        self.l_font = QLabel(f'{self.s_font.value()} px'); self.l_font.setFixedWidth(56)
        g.addWidget(self.l_font, r, 2)
        self.s_font.valueChanged.connect(lambda v: self.l_font.setText(f'{v} px'))
        r += 1
        g.addWidget(QLabel('弹窗大小'), r, 0)
        self.s_bubble = QSliderH(60, 160)
        self.s_bubble.setValue(round(float(self.cfg.get('bubble_scale', 1.0) or 1.0) * 100))
        g.addWidget(self.s_bubble, r, 1)
        self.l_bubble = QLabel(f'{self.s_bubble.value()}%'); self.l_bubble.setFixedWidth(56)
        g.addWidget(self.l_bubble, r, 2)
        self.s_bubble.valueChanged.connect(lambda v: self.l_bubble.setText(f'{v}%'))
        r += 1
        g.addWidget(QLabel('闲置多久开始跑'), r, 0)
        self.s_idle = QSpinBox(); self.s_idle.setRange(0, 600)
        self.s_idle.setSingleStep(5); self.s_idle.setSuffix(' 秒')
        self.s_idle.setValue(int(self.cfg.get('idle_run_sec', 45) or 0))
        g.addWidget(self.s_idle, r, 1, 1, 2)
        r += 1
        g.addWidget(QLabel('界面缩放'), r, 0)
        self.cb_ui_scale = QComboBox()
        for label, val in UI_SCALES:
            self.cb_ui_scale.addItem(label, val)
        cur_scale = float(self.cfg.get('ui_scale', 1.0) or 1.0)
        self.cb_ui_scale.blockSignals(True)
        i = self.cb_ui_scale.findData(cur_scale)
        self.cb_ui_scale.setCurrentIndex(i if i >= 0 else 0)
        self.cb_ui_scale.blockSignals(False)
        self.cb_ui_scale.currentIndexChanged.connect(self._on_ui_scale)
        g.addWidget(self.cb_ui_scale, r, 1, 1, 2)
        lay.addLayout(g)
        lay.addWidget(_hint(
            '界面缩放选完立刻生效并自动记忆。窗口可以直接拖边缘调大小、点右上角最大化，'
            '下次打开会保持上次的位置和尺寸；觉得字小就选 125% 或 150%。'))

        self.c_peek = QCheckBox('拖到屏幕左右边缘时，趴在那里看你')
        self.c_peek.setChecked(bool(self.cfg.get('enable_peek', True)))
        self.c_tips = QCheckBox('每隔几分钟语音说一条安全小贴士（不弹窗，可关）')
        self.c_tips.setChecked(bool(self.cfg.get('enable_tips', True)))
        self.c_remind = QCheckBox('还没配 API 时每天提醒我一次（取消则不再提醒）')
        self.c_remind.setChecked(bool(self.cfg.get('api_remind', True)))
        for c in (self.c_peek, self.c_tips, self.c_remind):
            lay.addWidget(c)
        lay.addWidget(_hint('提示：拖动 Doro 到屏幕边缘松手就会趴下；在它身上点一下就会回来。'))
        lay.addStretch(1)
        return w

    def _on_ui_scale(self):
        s = float(self.cb_ui_scale.currentData() or 1.0)
        self.cfg['ui_scale'] = s
        set_ui_scale(s)
        try:
            cm.save_config(self.cfg)
        except Exception:
            pass

    # -- 插件市场
    def _plugin_tab(self):
        w = QWidget(); lay = QVBoxLayout(w); lay.setContentsMargins(24, 22, 24, 18)
        lay.addWidget(_section('🛒 插件市场'))
        lay.addWidget(_hint(
            '在这里挑选、安装、管理 Doro 的插件。可安装插件随主程序内置；在线目录只决定「展示哪些插件」，'
            '不会执行远程给的下载地址或命令。'))

        top = QHBoxLayout()
        self.l_market_src = QLabel('目录：读取中…')
        self.l_market_src.setWordWrap(True)
        self.l_market_src.setStyleSheet(f'color:#8A8F98; font-size:{F(13)}px; border:none;')
        top.addWidget(self.l_market_src, 1)
        b_ref = QPushButton('刷新目录')
        b_ref.setObjectName('ghost')
        b_ref.clicked.connect(self._market_reload)
        top.addWidget(b_ref)
        lay.addLayout(top)

        self._market_catalog = []
        self._market_skip = 0
        self._market_src_kind = ''
        self._market_box = QVBoxLayout()
        self._market_box.setSpacing(14)
        lay.addLayout(self._market_box)
        self._market_reload()
        lay.addStretch(1)
        return w

    def _market_box_clear(self):
        while self._market_box.count():
            item = self._market_box.takeAt(0)
            wdg = item.widget()
            if wdg is not None:
                wdg.setParent(None)
                wdg.deleteLater()

    def _market_reload(self):
        """先显示内置目录，再在后台拉在线目录（不卡界面）。"""
        self._market_box_clear()
        if pm is None:
            self._market_catalog = []
            tip = QLabel('插件市场模块缺失（plugin_market.py），请检查安装包是否完整。')
            tip.setWordWrap(True)
            self._market_box.addWidget(tip)
            self.l_market_src.setText('目录：不可用')
            return
        try:
            entries = pm.load_bundled_catalog()
        except Exception as e:                       # noqa: BLE001
            self._market_catalog = []
            tip = QLabel('内置插件目录读取失败：%s' % e)
            tip.setWordWrap(True)
            self._market_box.addWidget(tip)
            self.l_market_src.setText('目录：不可用')
            return
        self._market_apply(entries, '内置目录')
        url = pm.catalog_url(self.cfg)
        if not url:
            return
        sig = getattr(self, '_market_sig', None)
        if sig is None:
            sig = _MarketSignals()
            sig.loaded.connect(self._market_on_remote)
            self._market_sig = sig
        self.l_market_src.setText(
            '目录：内置目录 · %d 个插件（正在后台检查在线更新…）' % len(entries))

        def work():
            try:
                ents = pm.fetch_catalog(url, timeout=5)
                sig.loaded.emit(ents, '')
            except Exception as e:                   # noqa: BLE001
                sig.loaded.emit(None, str(e)[:120])
        threading.Thread(target=work, daemon=True).start()

    def _market_on_remote(self, entries, err):
        try:
            if entries:
                self._market_apply(entries, '在线目录')
            else:
                self.l_market_src.setText(
                    '目录：内置目录 · %d 个插件（在线目录暂不可用：%s）'
                    % (len(self._market_catalog), err or '未知原因'))
        except RuntimeError:
            pass                                     # 窗口已关闭

    def _market_apply(self, entries, source):
        self._market_catalog = list(entries or [])
        self._market_src_kind = source
        self.l_market_src.setText('目录：%s · %d 个插件' % (source, len(self._market_catalog)))
        self._market_build_cards()

    def _market_build_cards(self):
        self._market_box_clear()
        entries = getattr(self, '_market_catalog', None) or []
        if not entries:
            tip = QLabel('插件目录是空的。')
            tip.setWordWrap(True)
            self._market_box.addWidget(tip)
            return
        installable = [e for e in entries if e.get('type') != 'builtin']
        builtin = [e for e in entries if e.get('type') == 'builtin']
        if installable:
            self._market_box.addWidget(_section('可安装的插件'))
            for e in installable:
                self._market_box.addWidget(self._market_card(e))
        if builtin:
            self._market_box.addWidget(_section('已内置的功能'))
            self._market_box.addWidget(_hint('这些功能随 Doro 主程序提供，不需要安装，也不会出现在卸载列表里。'))
            for e in builtin:
                self._market_box.addWidget(self._market_card(e))

    def _market_card(self, e):
        port = self.cfg.get('alert_port', 18777)
        if pm is not None:
            try:
                st = pm.plugin_status(e, port)
            except Exception as ex:                  # noqa: BLE001
                st = {'state': 'unknown', 'detail': '状态检查失败：%s' % ex}
        else:
            st = {'state': 'unknown', 'detail': ''}
        state = st.get('state', 'unknown')
        label = pm.STATE_LABELS.get(state, '未知') if pm is not None else '未知'
        if state in ('ready', 'builtin'):
            fg, bg = '#1a7f4b', '#E8F7EE'
        elif state in ('not_installed',):
            fg, bg = '#8A6074', '#FDECF3'
        else:
            fg, bg = '#9A6A12', '#FFF5E0'

        box = QGroupBox()
        vb = QVBoxLayout(box)
        vb.setContentsMargins(16, 14, 16, 14)
        vb.setSpacing(6)

        head = QHBoxLayout()
        name = QLabel('%s %s' % (e.get('icon', '🧩'), e.get('name', '')))
        name.setStyleSheet(f'color:{DEEP}; font-size:{F(16)}px; font-weight:bold; border:none;')
        head.addWidget(name)
        ver = QLabel('v%s' % e.get('version', ''))
        ver.setStyleSheet(f'color:#8A8F98; font-size:{F(13)}px; border:none;')
        head.addWidget(ver)
        badge = QLabel('  %s  ' % label)
        badge.setStyleSheet(
            f'color:{fg}; background:{bg}; font-size:{F(13)}px; font-weight:bold;'
            ' border:none; border-radius:8px; padding:2px 6px;')
        head.addWidget(badge)
        head.addStretch(1)
        vb.addLayout(head)

        summary = QLabel(e.get('summary', ''))
        summary.setWordWrap(True)
        summary.setStyleSheet(f'color:#3C4655; font-size:{F(14)}px; border:none;')
        vb.addWidget(summary)

        meta = []
        if e.get('author'):
            meta.append('作者：' + e['author'])
        if pm is not None and e.get('size'):
            meta.append('体积：' + pm.size_text(e['size']))
        if e.get('tags'):
            meta.append('标签：' + ' / '.join(e['tags']))
        if meta:
            vb.addWidget(_hint(' · '.join(meta)))

        if e.get('risk'):
            risk = QLabel('⚠ 权限与风险：' + e['risk'])
            risk.setWordWrap(True)
            risk.setStyleSheet(
                f'color:#9A6A12; background:#FFF7E6; font-size:{F(13)}px;'
                ' border:none; border-radius:8px; padding:6px 10px;')
            vb.addWidget(risk)

        if st.get('detail'):
            det = QLabel(st['detail'])
            det.setWordWrap(True)
            det.setStyleSheet(f'color:#5B6472; font-size:{F(13)}px; border:none;')
            vb.addWidget(det)

        if e.get('type') == 'edge_extension':
            installed = bool(st.get('installed'))
            row1 = QHBoxLayout()
            b_edge = QPushButton('重新安装到 Edge' if installed else '一键安装到 Edge')
            b_edge.clicked.connect(lambda _=False, ent=e: self._market_install(ent, 'edge'))
            row1.addWidget(b_edge)
            b_chr = QPushButton('改用 Chrome 安装')
            b_chr.setObjectName('ghost')
            b_chr.clicked.connect(lambda _=False, ent=e: self._market_install(ent, 'chrome'))
            row1.addWidget(b_chr)
            if installed:
                b_un = QPushButton('卸载')
                b_un.setObjectName('ghost')
                b_un.clicked.connect(lambda _=False, ent=e: self._market_uninstall(ent))
                row1.addWidget(b_un)
            row1.addStretch(1)
            vb.addLayout(row1)

            row2 = QHBoxLayout()
            b_dev = QPushButton('自动打开「开发人员模式」')
            b_dev.setObjectName('ghost')
            b_dev.clicked.connect(self._enable_dev_mode)
            b_chk = QPushButton('我装好了，帮我检查')
            b_chk.setObjectName('ghost')
            b_chk.clicked.connect(self._market_check)
            b_dir = QPushButton('打开插件目录')
            b_dir.setObjectName('ghost')
            b_dir.clicked.connect(self._open_plugin_dir)
            row2.addWidget(b_dev)
            row2.addWidget(b_chk)
            row2.addWidget(b_dir)
            row2.addStretch(1)
            vb.addLayout(row2)

            tip = _hint('浏览器安全限制：点安装后会自动复制路径并打开扩展页，'
                        '你只需点「加载解压缩的扩展」→ Ctrl+V 回车；再点「我装好了，帮我检查」。')
            vb.addWidget(tip)
        return box

    def _market_install(self, entry, browser):
        if pm is None:
            QMessageBox.warning(self, '提示', '插件市场模块缺失，无法安装。')
            return
        res = pm.install(entry)
        if not res.get('ok'):
            QMessageBox.warning(self, '安装失败', res.get('message') or '未知错误')
            return
        dst = res.get('path', '')
        if dst:
            QApplication.clipboard().setText(dst)
        open_extensions_page(browser)
        self._market_build_cards()
        QMessageBox.information(
            self, '已复制并打开扩展页',
            f'插件已放到：\n{dst}\n\n路径已复制到剪贴板。\n'
            '浏览器不允许程序替你点最后一步，请手动完成：\n'
            '1. 开发人员模式没开的话，先点「自动打开「开发人员模式」」\n'
            '2. 在扩展页点「加载解压缩的扩展」，地址栏 Ctrl+V 粘贴路径并回车\n'
            '3. 回来点「我装好了，帮我检查」。')

    def _market_uninstall(self, entry):
        if pm is None:
            return
        r = QMessageBox.question(
            self, '卸载插件',
            '确定要移除本机的「%s」插件文件吗？\n\n'
            '浏览器里已经加载的扩展不会被自动删掉，'
            '需要你到扩展管理页里点「移除」。' % entry.get('name', ''),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if r != QMessageBox.Yes:
            return
        res = pm.uninstall(entry)
        (QMessageBox.information if res.get('ok') else QMessageBox.warning)(
            self, '卸载插件', res.get('message') or '')
        self._market_build_cards()

    def _market_check(self):
        lines, ok = plugin_status_text(self.cfg.get('alert_port', 18777))
        self._market_build_cards()
        (QMessageBox.information if ok else QMessageBox.warning)(
            self, '插件状态', '\n'.join(lines))

    def _enable_dev_mode(self):
        ok, msg = turn_on_dev_mode()
        if ok:
            open_extensions_page('edge')
            QMessageBox.information(self, '开发人员模式', msg)
        else:
            QMessageBox.warning(self, '开发人员模式', msg)

    def _open_plugin_dir(self):
        if not extension_installed():
            QMessageBox.information(self, '提示', '请先点「一键安装到 Edge」。')
            return
        try:
            os.startfile(cm.EXTENSION_DST)
        except Exception:
            pass

    # -- 关于
    # -- 桌宠形象（Live2D）
    def _appearance_tab(self):
        w = QWidget(); lay = QVBoxLayout(w); lay.setContentsMargins(24, 22, 24, 18)
        lay.addWidget(_section('桌宠形象 · Live2D / Wallpaper Engine 式交互'))
        form = QFormLayout(); form.setSpacing(12)
        self.cb_appearance = QComboBox()
        self.cb_appearance.addItem('像素 Doro（内置贴图）', 'pixel')
        self.cb_appearance.addItem('Live2D 模型（可导入、会动）', 'live2d')
        i = self.cb_appearance.findData(self.cfg.get('appearance', 'pixel'))
        self.cb_appearance.setCurrentIndex(max(0, i))
        form.addRow('形象来源', self.cb_appearance)

        self.cb_l2d_model = QComboBox()
        self._refresh_model_list()
        form.addRow('当前模型', self.cb_l2d_model)
        lay.addLayout(form)

        row = QHBoxLayout()
        b1 = QPushButton('导入模型（选 .model3.json）'); b1.setObjectName('ghost')
        b1.clicked.connect(self._import_model_json)
        b2 = QPushButton('导入模型文件夹'); b2.setObjectName('ghost')
        b2.clicked.connect(self._import_model_dir)
        b4 = QPushButton('导入 Live2DViewerEX 包（.lpk）'); b4.setObjectName('ghost')
        b4.clicked.connect(self._import_lpk_file)
        b3 = QPushButton('打开模型库'); b3.setObjectName('ghost')
        b3.clicked.connect(lambda: os.startfile(live2d_view.ensure_root()))
        row.addWidget(b1); row.addWidget(b2); row.addWidget(b4); row.addWidget(b3); row.addStretch(1)
        lay.addLayout(row)

        if live2d_view.available():
            st = '✅ Live2D 渲染组件就绪（Cubism SDK 5 / OpenGL）'
            color = '#1a7f4b'
        else:
            st = ('⚠ 渲染组件不可用，导入的模型会以立绘静态显示：'
                  + live2d_view.unavailable_reason())
            color = '#C98A1B'
        l = QLabel(st); l.setWordWrap(True)
        l.setStyleSheet(f'color:{color}; font-size:{F(14)}px; border:none;')
        lay.addWidget(l)

        g = QGridLayout(); g.setVerticalSpacing(15); g.setHorizontalSpacing(16)
        r = 0
        g.addWidget(QLabel('模型大小'), r, 0)
        self.s_l2d_scale = QSliderH(50, 200)
        self.s_l2d_scale.setValue(round(float(self.cfg.get('live2d_scale', 1.0)) * 100))
        g.addWidget(self.s_l2d_scale, r, 1); r += 1
        g.addWidget(QLabel('不透明度'), r, 0)
        self.s_l2d_alpha = QSliderH(30, 100)
        self.s_l2d_alpha.setValue(round(float(self.cfg.get('live2d_opacity', 1.0)) * 100))
        g.addWidget(self.s_l2d_alpha, r, 1); r += 1
        g.addWidget(QLabel('渲染帧率'), r, 0)
        self.sp_fps = QSpinBox(); self.sp_fps.setRange(10, 60)
        self.sp_fps.setSuffix(' fps')
        self.sp_fps.setValue(int(self.cfg.get('live2d_fps', 30)))
        g.addWidget(self.sp_fps, r, 1); r += 1
        lay.addLayout(g)

        # ---- 模型自带语音 / 台词 ----
        voice_box = QGroupBox('🔊 模型自带语音与台词')
        vl = QVBoxLayout(voice_box)
        self.c_l2d_voice = QCheckBox('点击桌宠时播放模型绑定的语音（动作与配音同步）')
        self.c_l2d_voice.setChecked(bool(self.cfg.get('live2d_voice', True)))
        vl.addWidget(self.c_l2d_voice)
        self.c_l2d_fallback = QCheckBox('模型没写 Sound 字段时，随机播放包内音频')
        self.c_l2d_fallback.setChecked(bool(self.cfg.get('live2d_voice_fallback', False)))
        vl.addWidget(self.c_l2d_fallback)
        vrow = QHBoxLayout()
        vrow.addWidget(QLabel('配音音量'))
        self.s_l2d_vol = QSliderH(0, 100)
        self.s_l2d_vol.setValue(round(float(self.cfg.get('live2d_voice_volume', 0.7)) * 100))
        vrow.addWidget(self.s_l2d_vol, 1)
        self.l_l2d_vol = QLabel(f'{self.s_l2d_vol.value()}%'); self.l_l2d_vol.setFixedWidth(56)
        self.s_l2d_vol.valueChanged.connect(lambda v: self.l_l2d_vol.setText(f'{v}%'))
        vrow.addWidget(self.l_l2d_vol)
        b_voice = QPushButton('试听一条'); b_voice.setObjectName('ghost')
        b_voice.clicked.connect(self._preview_model_voice)
        vrow.addWidget(b_voice)
        vl.addLayout(vrow)
        self.l_voice_info = QLabel('')
        self.l_voice_info.setWordWrap(True)
        self.l_voice_info.setStyleSheet(f'color:#8A6074; font-size:{F(14)}px; border:none;')
        vl.addWidget(self.l_voice_info)
        vl.addWidget(_hint(
            '标准 Cubism 模型在 .model3.json 的 Motions 里用 Sound 绑定配音，Text / Caption 是台词；'
            'Live2DViewerEX 的 .lpk 里加密的 wav / mp3 / ogg 会自动解密还原。'
            '静态降级模型点击也会播包内配音；安全告警的语音播报优先级更高，不会叠着响。'))
        lay.addWidget(voice_box)
        self.cb_l2d_model.currentIndexChanged.connect(self._refresh_voice_info)
        self._refresh_voice_info()

        self.c_eye = QCheckBox('视线跟随鼠标（Wallpaper Engine 同款）')
        self.c_eye.setChecked(bool(self.cfg.get('live2d_eye_track', True)))
        self.c_through = QCheckBox('鼠标穿透：Doro 不挡你点下面的窗口（托盘菜单仍可用）')
        self.c_through.setChecked(bool(self.cfg.get('live2d_click_through', False)))
        lay.addWidget(self.c_eye); lay.addWidget(self.c_through)
        lay.addWidget(_hint(
            '标准 Cubism 3/4/5 模型包（.model3.json + .moc3 + textures）可动：呼吸、眨眼、视线跟随、点击触发动作。\n'
            'Live2DViewerEX 创意工坊的 .lpk / workshop 目录也能直接导：程序会自动解包还原，'
            '旧版 Cubism 3.x 的 moc3 一样可动（动作、物理、语音全保留）；'
            'Cubism 2 老模型或纯贴图则自动降级为静态立绘，损坏的模型也会自动回退，不会闪退。\n'
            '导入的模型只保存在本机，不会打进安装包；只处理你本机已有的包，不联网下载。'))
        lay.addStretch(1)
        return w

    def _refresh_voice_info(self):
        if not hasattr(self, 'l_voice_info'):
            return
        rel = self.cb_l2d_model.currentData() or ''
        if not rel:
            self.l_voice_info.setText('当前未选模型；导入带配音的模型后，这里会列出语音清单。')
            return
        try:
            info = live2d_audio.describe(rel)
        except Exception as e:
            self.l_voice_info.setText('扫描模型语音失败：%s' % e)
            return
        bound_ok = len([b for b in info['bound'] if b['path']])
        parts = ['检测到 %d 个音频文件' % len(info['sounds'])]
        if info['formats']:
            parts.append('格式 ' + '/'.join(info['formats']))
        parts.append('%d 条动作绑定（%d 条能定位到文件）' % (len(info['bound']), bound_ok))
        if info['captions']:
            parts.append('%d 条台词文本' % len(info['captions']))
        elif not info['sounds']:
            parts.append('这个模型没有配音，属正常情况')
        if info['sounds'] and not bound_ok:
            parts.append('未绑定动作，可勾选「随机播放包内音频」')
        self.l_voice_info.setText(' · '.join(parts))

    def _preview_model_voice(self):
        rel = self.cb_l2d_model.currentData() or ''
        if not rel:
            QMessageBox.information(self, '试听', '先在上面选一个模型。')
            return
        try:
            info = live2d_audio.describe(rel)
        except Exception as e:
            QMessageBox.warning(self, '试听失败', str(e))
            return
        pool = [b['path'] for b in info['bound'] if b['path']] or info['sounds']
        if not pool:
            QMessageBox.information(self, '试听', '这个模型包里没有找到音频文件。')
            return
        if getattr(self, '_voice_preview', None) is None:
            self._voice_preview = live2d_audio.ModelVoice()
        self._voice_preview.set_volume(self.s_l2d_vol.value() / 100.0)
        ok, msg = self._voice_preview.play(pool[0])
        if ok:
            self.l_voice_info.setText('正在试听：' + os.path.basename(pool[0]))
        else:
            QMessageBox.warning(self, '试听失败', msg)

    def _refresh_model_list(self):
        self.cb_l2d_model.clear()
        self.cb_l2d_model.addItem('（未导入任何模型）', '')
        for name, rel, _ in live2d_view.list_models():
            self.cb_l2d_model.addItem(name, rel)
        cur = self.cfg.get('live2d_model', '')
        i = self.cb_l2d_model.findData(cur)
        if i < 0 and cur:
            # 旧版本导入把 rel 指向具体图片 / model3.json，与列表条目可能
            # 不完全一致：按所在文件夹兜底匹配，避免选中项被清空
            folder = str(cur).replace('\\', '/').split('/')[0]
            for idx in range(self.cb_l2d_model.count()):
                d = str(self.cb_l2d_model.itemData(idx) or '')
                if d and d.replace('\\', '/').split('/')[0] == folder:
                    i = idx
                    break
        if i < 0 and self.cfg.get('appearance') == 'live2d' \
                and self.cb_l2d_model.count() > 1:
            # 形象是 Live2D 但当前没有选中模型（历史版本保存的空值）：
            # 自动选第一个，否则「保存」会什么都不发生
            i = 1
        if i >= 0:
            self.cb_l2d_model.setCurrentIndex(i)

    def _do_import(self, path):
        if lpk_import.is_lpk_source(path):
            return self._do_import_lpk(path)
        rel, err = live2d_view.import_model(path)
        if err:
            QMessageBox.warning(self, '导入失败', err + '\n\n请确认模型包里含 .model3.json、.moc3 和 textures 目录。')
            return
        self.cfg['live2d_model'] = rel
        self.cfg['appearance'] = 'live2d'
        self.cb_appearance.setCurrentIndex(self.cb_appearance.findData('live2d'))
        self._refresh_model_list()
        cm.save_config(self.cfg)
        QMessageBox.information(self, '导入成功', f'模型已加入模型库：{rel}\n点「保存」后立即切换。')

    def _import_model_json(self):
        p, _ = QFileDialog.getOpenFileName(
            self, '选择 Live2D 模型描述文件', '',
            'Live2D 模型 (*.model3.json *.model.json);;所有文件 (*)')
        if p:
            self._do_import(p)

    def _import_model_dir(self):
        p = QFileDialog.getExistingDirectory(
            self, '选择模型文件夹（Cubism 模型包 / Live2DViewerEX workshop 目录）')
        if p:
            self._do_import(p)

    def _import_lpk_file(self):
        p, _ = QFileDialog.getOpenFileName(
            self, '选择 Live2DViewerEX 模型包（同目录需有 config.json）', '',
            'Live2DViewerEX 包 (*.lpk);;所有文件 (*)')
        if p:
            self._do_import(p)

    def _do_import_lpk(self, path):
        rel, mode, note = live2d_view.import_lpk(path)
        if not rel:
            QMessageBox.warning(self, '导入失败',
                                note + '\n\n提示：创意工坊包需要同目录的 config.json（含 fileId / metaData）才能解密。')
            return
        if mode == 'live2d':
            # 安全探针：损坏的模型在子进程里验证，不让主程序冒闪退风险
            ok, why = live2d_view.probe_model(live2d_view.model_path(rel))
            if not ok:
                folder = os.path.dirname(live2d_view.model_path(rel))
                img = live2d_view._largest_image(folder)
                if img:
                    rel = os.path.relpath(img, live2d_view.MODEL_ROOT)
                    mode = 'static'
                    note += '；模型文件损坏（%s），已自动转为静态立绘' % why
                else:
                    QMessageBox.warning(self, '导入失败', '模型文件损坏且包内没有可用贴图。')
                    return
        self.cfg['live2d_model'] = rel
        self.cfg['appearance'] = 'live2d'
        self.cb_appearance.setCurrentIndex(self.cb_appearance.findData('live2d'))
        self._refresh_model_list()
        cm.save_config(self.cfg)
        tail = ('点「保存」后立即切换：呼吸、眨眼、视线跟随、点击动作、'
                '模型自带语音全部可用。'
                if mode == 'live2d' else
                '点「保存」后显示为静态立绘（不会眨眼/跟随鼠标），但不会白屏。')
        QMessageBox.information(self, '导入成功', f'模型已加入模型库：{rel}\n\n{note}\n{tail}')

    # -- 语音输入
    def _voice_tab(self):
        w = QWidget(); lay = QVBoxLayout(w); lay.setContentsMargins(24, 22, 24, 18)
        lay.addWidget(_section('语音输入'))
        lay.addWidget(_hint(
            '按住聊天框的 🎤 说话，松手结束；短按一下会锁定录音，再点一下结束。'
            '说完停顿一下也会自动结束。识别结果只填进输入框，检查无误再按 Enter 发送。'))
        form = QFormLayout(); form.setSpacing(12)
        self.cb_voice_mode = QComboBox()
        self.cb_voice_mode.addItem('按住说话（松手结束，短按锁定）', 'push')
        self.cb_voice_mode.addItem('点击切换（点一下开始，再点结束）', 'toggle')
        i = self.cb_voice_mode.findData(self.cfg.get('voice_mode', 'push'))
        self.cb_voice_mode.setCurrentIndex(max(0, i))
        form.addRow('输入方式', self.cb_voice_mode)

        self.cb_mic = QComboBox()
        self.cb_mic.addItem('自动选择（推荐）', 'auto')
        try:
            import sounddevice as sd
            for idx, d in enumerate(sd.query_devices()):
                if d.get('max_input_channels', 0) > 0:
                    self.cb_mic.addItem(f'[{idx}] {d["name"][:44]}', idx)
        except Exception:
            self.cb_mic.addItem('（检测不到音频设备）', 'auto')
        cur = self.cfg.get('mic_device')
        i = self.cb_mic.findData('auto' if cur is None else cur)
        self.cb_mic.setCurrentIndex(i if i >= 0 else 0)
        form.addRow('麦克风', self.cb_mic)

        self.sp_silence = QDoubleSpinBox()
        self.sp_silence.setRange(0.5, 5.0); self.sp_silence.setSingleStep(0.1)
        self.sp_silence.setSuffix(' 秒')
        self.sp_silence.setValue(float(self.cfg.get('vad_silence', 1.2)))
        form.addRow('静音多久自动结束', self.sp_silence)

        self.sp_maxsec = QSpinBox()
        self.sp_maxsec.setRange(10, 120); self.sp_maxsec.setSuffix(' 秒')
        self.sp_maxsec.setValue(int(self.cfg.get('voice_max_sec', 30)))
        form.addRow('单次最长录音', self.sp_maxsec)
        lay.addLayout(form)
        lay.addWidget(_hint(
            '识别在本地离线完成（内置 Whisper 轻量模型，约 145MB），录音不会上传。'
            '没听到声音时可在这里换一个真实麦克风；Windows 还需在「设置 → 隐私 → 麦克风」'
            '允许桌面应用访问。'))
        lay.addStretch(1)
        return w

    # -- 启动与系统
    def _startup_tab(self):
        w = QWidget(); lay = QVBoxLayout(w); lay.setContentsMargins(24, 22, 24, 18)
        lay.addWidget(_section('启动与系统'))
        self.c_autostart = QCheckBox('开机自动启动 Doro（当前用户启动项，无需管理员权限）')
        self.c_autostart.setChecked(cm.autostart_enabled())
        self.sp_delay = QSpinBox(); self.sp_delay.setRange(0, 120)
        self.sp_delay.setSuffix(' 秒'); self.sp_delay.setFixedWidth(110)
        self.sp_delay.setValue(int(self.cfg.get('startup_delay', 0) or 0))
        row = QHBoxLayout(); row.addWidget(QLabel('开机后延迟启动')); row.addWidget(self.sp_delay)
        row.addStretch(1); lay.addLayout(row)
        self.c_minimized = QCheckBox('启动后只显示托盘图标（托盘菜单点「显示 Doro」再出现）')
        self.c_minimized.setChecked(bool(self.cfg.get('start_minimized', False)))
        self.c_checkplugin = QCheckBox('启动时自动检查运行环境并补装缺失的插件')
        self.c_checkplugin.setChecked(bool(self.cfg.get('auto_check_plugin', True)))
        for c in (self.c_autostart, self.c_minimized, self.c_checkplugin):
            lay.addWidget(c)
        lay.addWidget(_hint(
            '延迟启动可以避免开机瞬间抢占资源；环境自检会检查语音引擎、模型、端口、'
            '浏览器、插件完整性，能自动补的静默补好，补不了的才提示你。'))
        lay.addStretch(1)
        return w

    # -- 环境自检
    def _doctor_tab(self):
        w = QWidget(); lay = QVBoxLayout(w); lay.setContentsMargins(24, 22, 24, 18)
        lay.addWidget(_section('运行环境自检'))
        row = QHBoxLayout()
        b1 = QPushButton('重新检测'); b1.clicked.connect(lambda: self._run_doctor(False))
        b2 = QPushButton('一键修复可修复项'); b2.clicked.connect(self._run_fix)
        b3 = QPushButton('含模型连通性测试'); b3.setObjectName('ghost')
        b3.clicked.connect(lambda: self._run_doctor(True))
        row.addWidget(b1); row.addWidget(b2); row.addWidget(b3); row.addStretch(1)
        lay.addLayout(row)
        self.doc_view = QTextBrowser()
        self.doc_view.setStyleSheet(
            'QTextBrowser{border:1px solid #F6D6E4;border-radius:8px;background:white;'
            'font-size:%dpx;color:#3C4655;padding:8px;}' % F(14))
        lay.addWidget(self.doc_view, 1)
        self.l_doc = QLabel(''); self.l_doc.setWordWrap(True)
        lay.addWidget(self.l_doc)
        QTimer.singleShot(80, lambda: self._run_doctor(False))
        return w

    def _run_doctor(self, network):
        self.doc_view.setHtml('<p style="color:#8A8F98">正在检测…</p>' if network else '')
        QApplication.processEvents()
        try:
            items = env_doctor.check_all(self.cfg, include_network=network)
        except Exception as e:
            self.doc_view.setHtml(f'<p style="color:#C0392B">检测失败：{e}</p>')
            return
        icon = {'ok': '✅', 'warn': '⚠', 'fail': '❌', 'info': 'ℹ'}
        color = {'ok': '#1a7f4b', 'warn': '#C98A1B', 'fail': '#C0392B', 'info': '#6A7A8A'}
        rows = ''.join(
            f'<p style="margin:3px 0">{icon[i["status"]]} <b>{i["name"]}</b>　'
            f'<span style="color:{color[i["status"]]}">{i["detail"]}</span></p>'
            for i in items)
        fixable = [i for i in items if i.get('fix')]
        self.doc_view.setHtml(rows)
        self.l_doc.setText(
            f'共 {len(items)} 项：{sum(1 for i in items if i["status"] == "ok")} 正常、'
            f'{sum(1 for i in items if i["status"] == "warn")} 提醒、'
            f'{sum(1 for i in items if i["status"] == "fail")} 异常'
            + (f'；{len(fixable)} 项可一键修复' if fixable else '；没有需要修复的项'))

    def _run_fix(self):
        try:
            actions, rest = env_doctor.fix(self.cfg)
        except Exception as e:
            QMessageBox.warning(self, '修复失败', str(e))
            return
        self._run_doctor(False)
        if self.on_apply:
            self.on_apply()
        msg = '\n'.join('· ' + a for a in actions) if actions else '· 没有需要自动修复的项目'
        if rest:
            msg += '\n\n仍需你处理：\n' + '\n'.join('· ' + i['detail'] for i in rest)
        QMessageBox.information(self, '修复完成', msg)

    # -- 站点学习（拖拽网址 → 分析 → 记住选择 → 降级小窗）
    def _site_tab(self):
        w = QWidget(); lay = QVBoxLayout(w); lay.setContentsMargins(24, 22, 24, 18)
        lay.addWidget(_section('🧠 站点学习（拖拽网址 → 分析 → 记住选择）'))
        lay.addWidget(_hint(
            '把浏览器地址栏的链接直接拖到 Doro 身上，或用托盘菜单「🔗 拖入 / 粘贴网址，让 Doro 分析」。'
            'Doro 只分析网址字符串本身，不会偷偷打开或下载页面。'))
        self.c_site_enabled = QCheckBox('启用站点学习与网址拖拽分析')
        self.c_site_enabled.setChecked(bool(self.cfg.get('site_learn_enabled', True)))
        self.c_site_soft = QCheckBox('选过「继续访问」的站点，以后只弹小窗提示（不弹完整告警卡）')
        self.c_site_soft.setChecked(bool(self.cfg.get('site_soft_hint', True)))
        self.c_site_llm = QCheckBox('配了模型服务时用 AI 分析网址（关掉则只用本地规则）')
        self.c_site_llm.setChecked(bool(self.cfg.get('site_use_llm', True)))
        for c in (self.c_site_enabled, self.c_site_soft, self.c_site_llm):
            lay.addWidget(c)
        lay.addWidget(_hint(
            '没配 API 也能用：分析卡会明确标注「本地规则」，不会把规则结果说成 AI 判断。'))
        lay.addWidget(_section('已记住的站点'))
        self.site_list = QListWidget()
        self.site_list.setMinimumHeight(170)
        lay.addWidget(self.site_list, 1)
        row = QHBoxLayout(); row.setSpacing(10)
        b_strict = QPushButton('改回完整告警')
        b_del = QPushButton('删除选中')
        b_clear = QPushButton('清空全部')
        b_refresh = QPushButton('刷新')
        for b in (b_strict, b_del, b_clear, b_refresh):
            b.setObjectName('ghost'); row.addWidget(b)
        b_strict.clicked.connect(self._site_strict)
        b_del.clicked.connect(self._site_del)
        b_clear.clicked.connect(self._site_clear)
        b_refresh.clicked.connect(self._refresh_sites)
        lay.addLayout(row)
        lay.addWidget(_hint(
            '记忆按域名保存，只存在本机 %APPDATA%\\DoroPet\\config.json，'
            '不会随安装包传给别人。'))
        self._refresh_sites()
        return w

    def _refresh_sites(self):
        if not hasattr(self, 'site_list'):
            return
        self.site_list.clear()
        rows = site_learning.rows(self.cfg)
        if not rows:
            self.site_list.addItem(
                '（还没有记录：拖一个网址给 Doro，选一次「继续访问」就会出现在这里）')
            return
        for host, dec, risk, label, ts, hits in rows:
            self.site_list.addItem(
                f'{host}   │   {dec}   │   {risk} · {label}   │   {ts}   │   命中 {hits} 次')

    def _selected_host(self):
        item = self.site_list.currentItem()
        if not item:
            QMessageBox.information(self, '先选一条', '请先在列表里点选一个站点。')
            return ''
        t = item.text()
        if t.startswith('（'):
            return ''
        return t.split('│')[0].strip()

    def _site_strict(self):
        h = self._selected_host()
        if not h:
            return
        site_learning.set_decision(self.cfg, h, 'avoid')
        self._refresh_sites()

    def _site_del(self):
        h = self._selected_host()
        if not h:
            return
        site_learning.forget(self.cfg, h)
        self._refresh_sites()

    def _site_clear(self):
        r = QMessageBox.question(
            self, '清空站点记忆',
            '将删除全部已记住的站点，之后所有站点都会恢复成完整风险告警。确定吗？',
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if r != QMessageBox.Yes:
            return
        site_learning.clear(self.cfg)
        self._refresh_sites()

    # -- 主机安全监控（v2.5）
    def _guard_tab(self):
        w = QWidget(); lay = QVBoxLayout(w); lay.setContentsMargins(24, 20, 24, 16)
        lay.addWidget(_section('🛡 主机安全监控（进程 / CPU / 流量异常）'))
        lay.addWidget(_hint(
            'Doro 在本机定时采集系统指标，发现异常主动弹卡、语音播报并发送系统通知。'
            '只读取进程名、路径、命令行与计数器，不读取文件内容、不抓包、不上传任何数据。'))
        if not sys_guard.available():
            lay.addWidget(_hint('⚠ 当前环境缺少 psutil 依赖，主机监控不可用；桌宠其余功能不受影响。'))

        self.c_guard_enabled = QCheckBox('启用主机安全监控（托盘也可一键开关）')
        self.c_guard_enabled.setChecked(bool(self.cfg.get('sys_guard_enabled', True)))
        lay.addWidget(self.c_guard_enabled)
        row_sw = QHBoxLayout()
        self.c_guard_cpu = QCheckBox('整机 CPU 持续过高')
        self.c_guard_proc = QCheckBox('进程 CPU / 可疑进程')
        self.c_guard_net = QCheckBox('流量突增')
        self.c_guard_cpu.setChecked(bool(self.cfg.get('sys_watch_cpu', True)))
        self.c_guard_proc.setChecked(bool(self.cfg.get('sys_watch_proc', True)))
        self.c_guard_net.setChecked(bool(self.cfg.get('sys_watch_net', True)))
        for c in (self.c_guard_cpu, self.c_guard_proc, self.c_guard_net):
            row_sw.addWidget(c)
        row_sw.addStretch(1)
        lay.addLayout(row_sw)

        lay.addWidget(_section('判定阈值'))
        g = QGridLayout(); g.setSpacing(8)
        r = 0

        def _spin(key, default, lo, hi, label, suffix='', step=1):
            nonlocal r
            sp = QSpinBox(); sp.setRange(lo, hi); sp.setSingleStep(step)
            sp.setSuffix(suffix)
            try:
                sp.setValue(int(self.cfg.get(key, default)))
            except (TypeError, ValueError):
                sp.setValue(default)
            g.addWidget(QLabel(label), r, 0)
            g.addWidget(sp, r, 1)
            r += 1
            return sp

        self.sp_guard_cpu = _spin('sys_cpu_pct', 90, 30, 100, '整机 CPU 阈值', ' %')
        self.sp_guard_hold = _spin('sys_cpu_hold', 3, 1, 10, '连续几次超标才报', ' 次')
        self.sp_guard_proc_cpu = _spin('sys_proc_cpu_pct', 70, 20, 100, '单进程 CPU 阈值', ' %')
        self.sp_guard_net = _spin('sys_net_kbps', 5120, 128, 102400, '流量阈值', ' KB/s', 128)
        self.sp_guard_interval = _spin('sys_interval_sec', 5, 2, 60, '采样间隔', ' 秒')
        self.sp_guard_cooldown = _spin('sys_cooldown_sec', 120, 10, 3600, '同一告警冷却', ' 秒', 10)
        g.setColumnStretch(1, 1)
        lay.addLayout(g)
        lay.addWidget(_hint(
            '阈值越保守越不打扰：编译、游戏、云盘同步都会短暂拉高 CPU / 流量，'
            '「连续次数 + 冷却」就是为避免这类正常峰值刷屏。'))

        row2 = QHBoxLayout()
        self.c_guard_voice = QCheckBox('异常时语音播报')
        self.c_guard_tray = QCheckBox('系统托盘通知')
        self.c_guard_new = QCheckBox('普通新进程也提醒（默认只报可疑进程）')
        self.c_guard_voice.setChecked(bool(self.cfg.get('sys_notify_voice', True)))
        self.c_guard_tray.setChecked(bool(self.cfg.get('sys_notify_tray', True)))
        self.c_guard_new.setChecked(bool(self.cfg.get('sys_alert_new_proc', False)))
        for c in (self.c_guard_voice, self.c_guard_tray, self.c_guard_new):
            row2.addWidget(c)
        row2.addStretch(1)
        lay.addLayout(row2)

        lay.addWidget(_section('进程白名单'))
        row3 = QHBoxLayout()
        self.ed_guard_allow = QLineEdit()
        self.ed_guard_allow.setPlaceholderText('进程名，如 idea64.exe（不区分大小写）')
        b_add = QPushButton('添加'); b_add.setObjectName('ghost')
        b_del = QPushButton('删除选中'); b_del.setObjectName('ghost')
        row3.addWidget(self.ed_guard_allow, 1); row3.addWidget(b_add); row3.addWidget(b_del)
        lay.addLayout(row3)
        self.guard_allow_list = QListWidget(); self.guard_allow_list.setMaximumHeight(84)
        for n in (self.cfg.get('sys_allowlist') or []):
            self.guard_allow_list.addItem(str(n))
        lay.addWidget(self.guard_allow_list)
        b_add.clicked.connect(self._guard_add_allow)
        b_del.clicked.connect(self._guard_del_allow)

        lay.addWidget(_section('近期告警'))
        self.guard_log = QListWidget(); self.guard_log.setMinimumHeight(96)
        lay.addWidget(self.guard_log, 1)
        row4 = QHBoxLayout()
        b_check = QPushButton('📊 立即体检一次'); b_check.setObjectName('ghost')
        b_demo = QPushButton('🚨 演示一条告警'); b_demo.setObjectName('ghost')
        b_refresh = QPushButton('刷新'); b_refresh.setObjectName('ghost')
        b_clear = QPushButton('清空记录'); b_clear.setObjectName('ghost')
        for b in (b_check, b_demo, b_refresh, b_clear):
            row4.addWidget(b)
        row4.addStretch(1)
        lay.addLayout(row4)
        b_check.clicked.connect(self._guard_check_now)
        b_demo.clicked.connect(self._guard_demo)
        b_refresh.clicked.connect(self._refresh_guard_log)
        b_clear.clicked.connect(self._guard_clear_log)
        self._refresh_guard_log()
        return w

    def _guard_add_allow(self):
        n = self.ed_guard_allow.text().strip().lower()
        if not n:
            return
        exists = [self.guard_allow_list.item(i).text()
                  for i in range(self.guard_allow_list.count())]
        if n not in exists:
            self.guard_allow_list.addItem(n)
        self.ed_guard_allow.clear()

    def _guard_del_allow(self):
        it = self.guard_allow_list.currentItem()
        if it:
            self.guard_allow_list.takeItem(self.guard_allow_list.row(it))

    def _refresh_guard_log(self):
        if not hasattr(self, 'guard_log'):
            return
        self.guard_log.clear()
        rows = sys_guard.RECENT_ALERTS
        if not rows:
            self.guard_log.addItem(
                '（暂无告警：可点「演示一条告警」看效果，或等真实异常触发）')
            return
        for a in reversed(rows[-30:]):
            self.guard_log.addItem(
                f"{a.get('time','')}  │  {a.get('title','')}  │  "
                f"{a.get('subject','')}  │  {a.get('level','')} {a.get('score','')}")

    def _guard_check_now(self):
        s = sys_guard.Guard(self.cfg).status()
        if not s.get('ok'):
            QMessageBox.information(self, '体检失败', str(s.get('error', '采集失败')))
            return
        top = '、'.join(f'{n} {c}%' for n, c, _ in s['top'][:3]) or '（无）'
        QMessageBox.information(
            self, '主机体检结果',
            f"采集时间：{s['time']}\n"
            f"整机 CPU：{s['cpu']}%（阈值 {s['cpu_limit']:.0f}%）\n"
            f"进程数：{s['proc_count']}\n"
            f"占用最高：{top}\n"
            f"累计上行：{s['sent_mb']} MB　累计下行：{s['recv_mb']} MB\n\n"
            f"启用的规则：{', '.join(s['watch']) or '（无）'}")

    def _guard_demo(self):
        a = sys_guard.Guard(self.cfg).demo_alert()
        sys_guard.note_alert(a)
        self._refresh_guard_log()
        QMessageBox.information(
            self, '演示告警已记录',
            '样例告警已写入「近期告警」列表。\n'
            '想看完整的弹卡 + 语音 + 系统通知效果，请用托盘菜单「🚨 演示一条主机告警」。')

    def _guard_clear_log(self):
        sys_guard.RECENT_ALERTS.clear()
        self._refresh_guard_log()

    # ---------------------------------------------------------------- 任务与交互
    def _task_tab(self):
        w = QWidget(); lay = QVBoxLayout(w); lay.setContentsMargins(24, 20, 24, 16)
        lay.addWidget(_section('🤖 让 Doro 做事（受限白名单工具）'))
        lay.addWidget(_hint(
            '把一句自然语言变成一次明确的本机工具调用：只读查询直接做，'
            '会改动设置/进程的动作必须先弹确认卡由你点「确认执行」。'
            '删文件、关机、改注册表、发消息、关防护、模拟键鼠、读密码等一律拒绝。\n'
            '设计参考 UFO² 的 API 执行 + BANDORI 的手动授权 + Open Interpreter 的二次确认；'
            '本机键鼠被系统拦截，所以不做 GUI 自动化。'))

        self.c_task_enabled = QCheckBox('启用「让 Doro 做事」（本地规则解析，不需要 API）')
        self.c_task_enabled.setChecked(bool(self.cfg.get('task_agent_enabled', True)))
        lay.addWidget(self.c_task_enabled)
        row = QHBoxLayout()
        self.c_task_llm = QCheckBox('配了 API 时用模型辅助理解指令')
        self.c_task_actions = QCheckBox('允许动作类工具')
        self.c_task_confirm = QCheckBox('动作类必须二次确认（强烈建议保持开启）')
        self.c_task_speak = QCheckBox('任务结果语音播报')
        self.c_task_llm.setChecked(bool(self.cfg.get('task_use_llm', True)))
        self.c_task_actions.setChecked(bool(self.cfg.get('task_allow_actions', True)))
        self.c_task_confirm.setChecked(bool(self.cfg.get('task_confirm_actions', True)))
        self.c_task_speak.setChecked(bool(self.cfg.get('task_speak_result', False)))
        for c in (self.c_task_llm, self.c_task_actions, self.c_task_confirm, self.c_task_speak):
            row.addWidget(c)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(_hint(
            '关掉「允许动作类」后只剩只读查询；关掉「必须二次确认」等于让 Doro 直接动手，'
            '仅在课堂演示可控环境里才建议这么做。'))

        lay.addWidget(_section('工具白名单（取消勾选 = 停用该工具）'))
        self.task_tool_list = QListWidget()
        self.task_tool_list.setMinimumHeight(140)
        disabled = set(self.cfg.get('task_disabled_tools') or [])
        for t in task_agent.tool_rows():
            it = QListWidgetItem(
                f'{t["name"]}　[{ "需确认" if t["group"] == "action" else "只读" }] '
                f'— {t["desc"]}')
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Unchecked if t['id'] in disabled else Qt.Checked)
            it.setData(Qt.UserRole, t['id'])
            self.task_tool_list.addItem(it)
        lay.addWidget(self.task_tool_list)
        lay.addWidget(_hint(
            '无论这里怎么勾，工具集本身是写死在程序里的白名单；模型和用户输入都不能新增工具。'))

        lay.addWidget(_section('主动搭话（硬件阈值触发）'))
        self.c_proactive = QCheckBox('CPU / 内存持续偏高时，Doro 主动开口提醒')
        self.c_proactive.setChecked(bool(self.cfg.get('proactive_enabled', True)))
        lay.addWidget(self.c_proactive)
        g = QGridLayout(); g.setSpacing(8); r = 0

        def _tspin(key, default, lo, hi, label, suffix='', step=5):
            nonlocal r
            sp = QSpinBox(); sp.setRange(lo, hi); sp.setSingleStep(step)
            sp.setSuffix(suffix)
            try:
                sp.setValue(int(self.cfg.get(key, default)))
            except (TypeError, ValueError):
                sp.setValue(default)
            g.addWidget(QLabel(label), r, 0); g.addWidget(sp, r, 1)
            r += 1
            return sp

        self.sp_pro_cpu = _tspin('proactive_cpu_pct', 85, 40, 100, 'CPU 阈值', ' %')
        self.sp_pro_mem = _tspin('proactive_mem_pct', 90, 40, 100, '内存阈值', ' %')
        self.sp_pro_cd = _tspin('proactive_cooldown_sec', 600, 30, 7200,
                                '两次搭话最短间隔', ' 秒', 30)
        self.c_pro_voice = QCheckBox('主动搭话时也播语音（默认只弹小窗，不吵）')
        self.c_pro_voice.setChecked(bool(self.cfg.get('proactive_voice', False)))
        g.addWidget(self.c_pro_voice, r, 0, 1, 2)
        g.setColumnStretch(1, 1)
        lay.addLayout(g)

        lay.addWidget(_section('近期任务记录'))
        self.task_log = QListWidget(); self.task_log.setMinimumHeight(96)
        lay.addWidget(self.task_log, 1)
        row2 = QHBoxLayout()
        b_open = QPushButton('🤖 打开任务卡'); b_open.setObjectName('ghost')
        b_help = QPushButton('试一句「你能做什么」'); b_help.setObjectName('ghost')
        b_demo = QPushButton('💬 演示主动搭话'); b_demo.setObjectName('ghost')
        b_refresh = QPushButton('刷新'); b_refresh.setObjectName('ghost')
        b_clear = QPushButton('清空记录'); b_clear.setObjectName('ghost')
        for b in (b_open, b_help, b_demo, b_refresh, b_clear):
            row2.addWidget(b)
        row2.addStretch(1)
        lay.addLayout(row2)
        b_open.clicked.connect(self._task_open_card)
        b_help.clicked.connect(lambda: self._task_run('你能做什么'))
        b_demo.clicked.connect(self._task_demo_proactive)
        b_refresh.clicked.connect(self._refresh_task_log)
        b_clear.clicked.connect(self._task_clear_log)
        self._refresh_task_log()
        return w

    def _task_pet(self):
        p = self.parent()
        return p if hasattr(p, 'open_task') else None

    def _task_open_card(self):
        p = self._task_pet()
        if p:
            p.open_task()

    def _task_run(self, text):
        p = self._task_pet()
        if p:
            p.run_command(text)
        else:
            QMessageBox.information(self, '任务卡', f'指令：{text}\n请从托盘打开任务卡执行。')

    def _task_demo_proactive(self):
        p = self._task_pet()
        if p and hasattr(p, 'demo_proactive'):
            p.demo_proactive()
        else:
            QMessageBox.information(self, '主动搭话',
                                    'CPU 连续偏高时，Doro 会主动开口提醒你（可在上方调阈值）。')

    def _refresh_task_log(self):
        if not hasattr(self, 'task_log'):
            return
        self.task_log.clear()
        rows = list(reversed(task_agent.RECENT_TASKS))[:20]
        if not rows:
            self.task_log.addItem('（还没有执行过任务，可以从托盘「🤖 让 Doro 做事…」开始）')
            return
        for r in rows:
            mark = '✅' if r.get('ok') else '⛔'
            self.task_log.addItem(
                f'{mark} {r.get("time", "")}  {r.get("name", "")}  '
                f'←「{r.get("text", "")}」  {r.get("summary", "")}')

    def _task_clear_log(self):
        task_agent.RECENT_TASKS.clear()
        self._refresh_task_log()

    def _about_tab(self):
        w = QWidget(); lay = QVBoxLayout(w); lay.setContentsMargins(24, 22, 24, 18)
        lay.addWidget(_section('Doro 智能安全桌宠 · v' + upd.CURRENT_VERSION))
        lay.addWidget(_hint(
            '注入类风险防护：浏览器插件（规则 + VGG 载荷分类）→ 本地告警 → 大模型语义复核。\n'
            '主题：不靠黑名单认字符，靠语义认意图。'))
        lay.addWidget(QLabel('配置位置：' + cm.CONFIG_PATH))
        lay.addWidget(_hint('配置与 API Key 保存在当前 Windows 用户目录，换账号/换电脑需重新填写。'))
        row = QHBoxLayout()
        b1 = QPushButton('打开配置目录'); b1.setObjectName('ghost')
        b1.clicked.connect(lambda: os.startfile(cm.config_dir()))
        b2 = QPushButton('重新运行设置向导'); b2.setObjectName('ghost')
        b2.clicked.connect(self._rerun_wizard)
        row.addWidget(b1); row.addWidget(b2); row.addStretch(1)
        lay.addLayout(row)

        # -- 联网更新（v2.8）--
        lay.addSpacing(12)
        lay.addWidget(_section('联网更新 · 仅 HTTPS 清单 + SHA256 校验'))
        lay.addWidget(_hint(
            '更新源是一个 JSON 清单地址（HTTPS）。Doro 只做两件事：'
            '检查版本号，以及下载并校验新版 exe；下载内容绝不会被执行，'
            '也不碰你的 API Key、站点记忆和已有设置。'))
        form = QFormLayout()
        self.e_update_url = QLineEdit(str(self.cfg.get('upd_url') or ''))
        self.e_update_url.setPlaceholderText('https://example.com/doropet/update.json')
        form.addRow('更新清单地址', self.e_update_url)
        lay.addLayout(form)
        self.c_upd_enabled = QCheckBox('启用联网更新')
        self.c_upd_enabled.setChecked(bool(self.cfg.get('upd_enabled', True)))
        self.c_upd_start = QCheckBox('启动后每天静默检查一次')
        self.c_upd_start.setChecked(bool(self.cfg.get('upd_check_on_start', True)))
        self.c_upd_auto = QCheckBox('发现新版时自动下载（下次启动才安装，仍不执行下载内容）')
        self.c_upd_auto.setChecked(bool(self.cfg.get('upd_auto_download', False)))
        for c in (self.c_upd_enabled, self.c_upd_start, self.c_upd_auto):
            lay.addWidget(c)
        up_row = QHBoxLayout()
        self.b_upd_check = QPushButton('🔍 检查更新')
        self.b_upd_check.clicked.connect(self._do_check_update)
        self.b_upd_install = QPushButton('⬇ 下载并安装（下次启动生效）')
        self.b_upd_install.setEnabled(False)
        self.b_upd_install.clicked.connect(self._do_download_update)
        self.b_upd_rollback = QPushButton('↩ 回滚到上一版本')
        self.b_upd_rollback.setObjectName('ghost')
        self.b_upd_rollback.setEnabled(upd.can_rollback())
        self.b_upd_rollback.clicked.connect(self._do_rollback_update)
        up_row.addWidget(self.b_upd_check)
        up_row.addWidget(self.b_upd_install)
        up_row.addWidget(self.b_upd_rollback)
        up_row.addStretch(1)
        lay.addLayout(up_row)
        self.l_update_status = QLabel('')
        self.l_update_status.setWordWrap(True)
        lay.addWidget(self.l_update_status)
        if upd.pending():
            self.l_update_status.setText('已有新版待安装：下次启动 Doro 时自动生效。')
        self._update_info = None
        self._upd_thread = None

        lay.addSpacing(14)
        lay.addWidget(_section('卸载'))
        lay.addWidget(_hint(
            '不想用了可以一键卸载：会自动结束进程、移除开机自启、删除程序目录、'
            '插件副本和快捷方式。个人配置默认保留，也可以选择一起删干净。'))
        row2 = QHBoxLayout()
        b3 = QPushButton('🗑 一键卸载…')
        b3.setObjectName('ghost')
        b3.setStyleSheet('color:#C0392B; border:1px solid #F0B7B7; '
                         'background:white; border-radius:9px; padding:11px 22px;')
        b3.clicked.connect(self._open_uninstall)
        row2.addWidget(b3)
        row2.addWidget(_hint('也可以直接双击安装目录里的「一键卸载.bat」'))
        row2.addStretch(1)
        lay.addLayout(row2)
        lay.addStretch(1)
        return w

    # -- 联网更新：后台线程，不卡界面 --
    def _start_update_worker(self, mode):
        if getattr(self, '_upd_thread', None) is not None and self._upd_thread.isRunning():
            self.l_update_status.setText('正在处理更新，请稍候…')
            return
        cfg = dict(self.cfg)
        cfg['upd_url'] = self.e_update_url.text().strip()
        worker = UpdateWorker(mode, cfg, info=getattr(self, '_update_info', None))
        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        # 绑到主线程对象的方法：AutoConnection 会自动排队到 GUI 线程，
        # 不能连 lambda（lambda 没有 QObject 线程归属，可能在工作线程里碰 UI）。
        worker.finished.connect(self._on_update_finished)
        worker.progress.connect(self._on_update_progress)
        thread.finished.connect(worker.deleteLater)
        self._upd_thread = thread
        self._upd_worker = worker
        self.l_update_status.setText('正在连接更新源…' if mode == 'check' else '正在下载新版…')
        thread.start()

    def _on_update_progress(self, done, total):
        pct = int(done * 100 / total) if total else 0
        self.l_update_status.setText('正在下载：%s / %s（%d%%）' % (
            upd.format_size(done), upd.format_size(total), pct))

    def _on_update_finished(self, res):
        thread = getattr(self, '_upd_thread', None)
        start_download = False
        try:
            if res.get('mode') == 'check' or 'available' in res:
                if not res.get('ok'):
                    self.l_update_status.setText('检查失败：' + res.get('error', '未知错误'))
                    return
                if res.get('available'):
                    self._update_info = res
                    self.b_upd_install.setEnabled(True)
                    self.l_update_status.setText(
                        '发现新版本 v%s（%s）· %s' % (
                            res.get('version', ''), res.get('released', ''),
                            res.get('notes', '') or '暂无更新说明'))
                    if getattr(self, '_download_after_check', False):
                        self._download_after_check = False
                        start_download = True
                else:
                    self._update_info = None
                    self.b_upd_install.setEnabled(False)
                    self.l_update_status.setText('已是最新版本（v%s）。' % upd.CURRENT_VERSION)
            elif res.get('ok'):
                self.l_update_status.setText(
                    '已下载 v%s：%s' % (res.get('version', ''), res.get('msg', '')))
                self.b_upd_rollback.setEnabled(True)
            else:
                self.l_update_status.setText('更新失败：' + res.get('error', res.get('msg', '未知错误')))
        finally:
            if thread is not None:
                thread.quit()
            if getattr(self, '_upd_thread', None) is thread:
                self._upd_thread = None
        if start_download:
            self._start_update_worker('download')

    def _do_check_update(self):
        self.cfg['upd_url'] = self.e_update_url.text().strip()
        self._download_after_check = False
        self._start_update_worker('check')

    def _do_download_update(self):
        if not getattr(self, '_update_info', None):
            self._download_after_check = True
            self._do_check_update()
            return
        self._start_update_worker('download')

    def _do_rollback_update(self):
        res = upd.rollback()
        self.l_update_status.setText(res.get('msg', ''))
        self.b_upd_rollback.setEnabled(upd.can_rollback())

    def _open_uninstall(self):
        dlg = UninstallDialog(self)
        if dlg.exec_() == QDialog.Accepted and dlg.launched:
            self.uninstall_requested = True
            self.reject()          # 关掉设置中心，让主程序收尾退出

    def _rerun_wizard(self):
        self.reject()
        dlg = SetupWizard(self.cfg)
        dlg.exec_()
        cm.save_config(self.cfg)
        if self.on_apply:
            self.on_apply()

    def closeEvent(self, e):
        _remember_window(self, self.cfg)
        try:
            cm.save_config(self.cfg)
        except Exception:
            pass
        super().closeEvent(e)

    def accept(self):
        _remember_window(self, self.cfg)
        # 懒加载后有些页可能从未打开过：这些控件不存在时保留原配置，
        # 不能因为没建控件就把用户已有设置覆盖成默认值。
        def checked(attr, key):
            c = getattr(self, attr, None)
            return bool(c.isChecked()) if c is not None else bool(self.cfg.get(key, False))

        def num(attr, key):
            w = getattr(self, attr, None)
            return w.value() if w is not None else self.cfg.get(key, 0)

        def current(attr, key):
            w = getattr(self, attr, None)
            return w.currentData() if w is not None else self.cfg.get(key)

        def ratio(attr, key):
            w = getattr(self, attr, None)
            return round(w.value() / 100.0, 2) if w is not None else self.cfg.get(key, 1.0)

        def ok(index):
            """该页是否完整构建成功。没打开过 / 构建失败 → 一律不回写。"""
            return self._tab_ok.get(index) is True

        def clamp(key, value, lo, hi, kind=float):
            """控件给出的值超出合法区间（含 0 / None / NaN）时保留用户原设置。

            这是「配置被写成 0」的最后一道闸：即使某页构建到一半、控件还没
            setValue，也不会把 chat_font=0、appearance=None 写进真实配置。
            """
            try:
                v = kind(value)
            except (TypeError, ValueError):
                return self.cfg.get(key)
            if v != v or v < lo or v > hi:      # v != v 判断 NaN
                return self.cfg.get(key)
            return v

        panel = getattr(self, 'model_panel', None)
        if ok(0) and panel is not None:
            panel.apply()
        if ok(4):        # 🎀 外观与行为
            self.cfg['pet_scale'] = clamp('pet_scale', ratio('s_scale', 'pet_scale'), 0.5, 2.0)
            self.cfg['chat_font'] = clamp('chat_font', int(num('s_font', 'chat_font')), 12, 40, int)
            self.cfg['bubble_scale'] = clamp('bubble_scale', ratio('s_bubble', 'bubble_scale'), 0.6, 1.8)
            self.cfg['idle_run_sec'] = clamp('idle_run_sec', int(num('s_idle', 'idle_run_sec')), 0, 600, int)
            self.cfg['enable_peek'] = checked('c_peek', 'enable_peek')
            self.cfg['enable_tips'] = checked('c_tips', 'enable_tips')
            self.cfg['api_remind'] = checked('c_remind', 'api_remind')
        # 联网更新（v2.8）：设置页回写，漏一个都会让提示"设了但没生效"
        if ok(7):        # ℹ 关于 / 更新
            if hasattr(self, 'e_update_url'):
                self.cfg['upd_url'] = self.e_update_url.text().strip()
            for key, attr in (
                ('upd_enabled', 'c_upd_enabled'),
                ('upd_check_on_start', 'c_upd_start'),
                ('upd_auto_download', 'c_upd_auto'),
            ):
                c = getattr(self, attr, None)
                if c is not None:
                    self.cfg[key] = bool(c.isChecked())
        if ok(8):        # 🧠 站点学习
            self.cfg['site_learn_enabled'] = checked('c_site_enabled', 'site_learn_enabled')
            self.cfg['site_soft_hint'] = checked('c_site_soft', 'site_soft_hint')
            self.cfg['site_use_llm'] = checked('c_site_llm', 'site_use_llm')
        if ok(9):        # 🛡 主机监控
            # 开关 / 规则 / 阈值 / 通知 / 白名单
            for key, attr in (
                ('sys_guard_enabled', 'c_guard_enabled'),
                ('sys_watch_cpu', 'c_guard_cpu'),
                ('sys_watch_proc', 'c_guard_proc'),
                ('sys_watch_net', 'c_guard_net'),
                ('sys_notify_voice', 'c_guard_voice'),
                ('sys_notify_tray', 'c_guard_tray'),
                ('sys_alert_new_proc', 'c_guard_new'),
            ):
                c = getattr(self, attr, None)
                if c is not None:
                    self.cfg[key] = bool(c.isChecked())
            for key, attr, lo, hi in (
                ('sys_cpu_pct', 'sp_guard_cpu', 10, 100),
                ('sys_cpu_hold', 'sp_guard_hold', 1, 60),
                ('sys_proc_cpu_pct', 'sp_guard_proc_cpu', 10, 100),
                ('sys_net_kbps', 'sp_guard_net', 64, 1048576),
                ('sys_interval_sec', 'sp_guard_interval', 1, 300),
                ('sys_cooldown_sec', 'sp_guard_cooldown', 5, 86400),
            ):
                sp = getattr(self, attr, None)
                if sp is not None:
                    self.cfg[key] = clamp(key, int(sp.value()), lo, hi, int)
            if hasattr(self, 'guard_allow_list'):
                self.cfg['sys_allowlist'] = [
                    self.guard_allow_list.item(i).text()
                    for i in range(self.guard_allow_list.count())
                ]
        if ok(10):       # 🤖 任务与交互
            # 任务开关 / 工具启停 / 主动搭话阈值
            for key, attr in (
                ('task_agent_enabled', 'c_task_enabled'),
                ('task_use_llm', 'c_task_llm'),
                ('task_allow_actions', 'c_task_actions'),
                ('task_confirm_actions', 'c_task_confirm'),
                ('task_speak_result', 'c_task_speak'),
                ('proactive_enabled', 'c_proactive'),
                ('proactive_voice', 'c_pro_voice'),
            ):
                c = getattr(self, attr, None)
                if c is not None:
                    self.cfg[key] = bool(c.isChecked())
            for key, attr, lo, hi in (
                ('proactive_cpu_pct', 'sp_pro_cpu', 10, 100),
                ('proactive_mem_pct', 'sp_pro_mem', 10, 100),
                ('proactive_cooldown_sec', 'sp_pro_cd', 10, 86400),
            ):
                sp = getattr(self, attr, None)
                if sp is not None:
                    self.cfg[key] = clamp(key, int(sp.value()), lo, hi, int)
            if hasattr(self, 'task_tool_list'):
                off = []
                for i in range(self.task_tool_list.count()):
                    it = self.task_tool_list.item(i)
                    if it.checkState() != Qt.Checked:
                        off.append(str(it.data(Qt.UserRole)))
                self.cfg['task_disabled_tools'] = off
        if ok(1):        # 🎨 形象
            app = current('cb_appearance', 'appearance')
            if app in ('pixel', 'live2d'):
                self.cfg['appearance'] = app
            model_rel = current('cb_l2d_model', 'live2d_model')
            if model_rel is not None:
                self.cfg['live2d_model'] = model_rel or ''
            if self.cfg['appearance'] == 'live2d' and not self.cfg['live2d_model']:
                # 明确告诉用户结果，而不是保存后什么都没发生
                QMessageBox.information(
                    self, '未选择 Live2D 模型',
                    '形象是 Live2D 但没有选择模型：本次保存将显示像素 Doro。\n'
                    '请先在「桌宠形象」页选择或导入一个模型。')
            self.cfg['live2d_scale'] = clamp(
                'live2d_scale', ratio('s_l2d_scale', 'live2d_scale'), 0.3, 2.0)
            self.cfg['live2d_opacity'] = clamp(
                'live2d_opacity', ratio('s_l2d_alpha', 'live2d_opacity'), 0.2, 1.0)
            self.cfg['live2d_fps'] = clamp(
                'live2d_fps', int(num('sp_fps', 'live2d_fps')), 10, 60, int)
            self.cfg['live2d_eye_track'] = checked('c_eye', 'live2d_eye_track')
            self.cfg['live2d_click_through'] = checked('c_through', 'live2d_click_through')
            self.cfg['live2d_voice'] = checked('c_l2d_voice', 'live2d_voice')
            self.cfg['live2d_voice_volume'] = clamp(
                'live2d_voice_volume', ratio('s_l2d_vol', 'live2d_voice_volume'), 0.0, 1.0)
            self.cfg['live2d_voice_fallback'] = checked('c_l2d_fallback', 'live2d_voice_fallback')
            ui = current('cb_ui_scale', 'ui_scale')
            if ui:
                self.cfg['ui_scale'] = clamp('ui_scale', float(ui), 0.8, 2.5)
                set_ui_scale(self.cfg['ui_scale'], apply=False)
        if ok(3):        # 🎤 语音
            mic = current('cb_mic', 'mic_device')
            if mic is not None or 'mic_device' not in self.cfg:
                self.cfg['mic_device'] = None if mic in (None, 'auto') else int(mic)
            vm = current('cb_voice_mode', 'voice_mode')
            if vm in ('push', 'toggle'):
                self.cfg['voice_mode'] = vm
            self.cfg['vad_silence'] = clamp(
                'vad_silence', round(float(num('sp_silence', 'vad_silence')), 1), 0.3, 5.0)
            self.cfg['voice_max_sec'] = clamp(
                'voice_max_sec', int(num('sp_maxsec', 'voice_max_sec')), 5, 120, int)
        if ok(5):        # 🚀 启动
            self.cfg['autostart'] = checked('c_autostart', 'autostart')
            self.cfg['startup_delay'] = clamp(
                'startup_delay', int(num('sp_delay', 'startup_delay')), 0, 120, int)
            self.cfg['start_minimized'] = checked('c_minimized', 'start_minimized')
            self.cfg['auto_check_plugin'] = checked('c_checkplugin', 'auto_check_plugin')
            cm.set_autostart(self.cfg['autostart'], self.cfg['startup_delay'])
        try:
            cm.save_config(self.cfg)
        except Exception as e:
            QMessageBox.warning(self, '保存失败', str(e))
        if self.on_apply:
            self.on_apply()
        super().accept()


def QSliderH(lo=50, hi=200):
    """小工具：横向滑块（保持原设置面板手感）"""
    from PyQt5.QtWidgets import QSlider
    s = QSlider(Qt.Horizontal)
    s.setRange(lo, hi)
    s.setTickPosition(QSlider.TicksBelow)
    s.setTickInterval(max(1, (hi - lo) // 6))
    return s


# ---------------------------------------------------------------- 首次启动向导
class SetupWizard(QWizard):
    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.setWindowTitle('Doro 智能安全桌宠 · 首次设置')
        self.setWizardStyle(QWizard.ModernStyle)
        self.setMinimumSize(800, 560)
        self.setStyleSheet(STYLE)
        _prepare_window(self, cfg, key='wizard_geometry',
                        base_w=1120, base_h=820)
        self.setOption(QWizard.NoBackButtonOnStartPage, True)
        self.addPage(WelcomePage(cfg))
        self.addPage(ModelPage(cfg))
        self.addPage(PluginPage())
        self.addPage(FinishPage())
        self.setButtonText(QWizard.NextButton, '下一步 →')
        self.setButtonText(QWizard.BackButton, '← 上一步')
        self.setButtonText(QWizard.FinishButton, '完成，开始使用')
        self.setButtonText(QWizard.CancelButton, '稍后再说')
        self.setButtonText(QWizard.HelpButton, '帮助')
        # 不置顶：初始化向导要能让位给浏览器去加载插件，否则浏览器始终在后面。

    def accept(self):
        self.cfg['setup_done'] = True
        _remember_window(self, self.cfg, 'wizard_geometry')
        try:
            cm.save_config(self.cfg)
        except Exception:
            pass
        super().accept()

    def reject(self):
        # 「稍后再说」：不再每次启动都弹，设置中心里可随时重新运行
        self.cfg['setup_done'] = True
        _remember_window(self, self.cfg, 'wizard_geometry')
        try:
            cm.save_config(self.cfg)
        except Exception:
            pass
        super().reject()


class WelcomePage(QWizardPage):
    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.setTitle('欢迎使用 Doro 智能安全桌宠')
        self.setSubTitle('花 1 分钟完成初始设置，之后随时可以在托盘「⚙ 设置」里改。')
        lay = QVBoxLayout(self)
        lay.setSpacing(16)
        lay.addWidget(_title('你好呀，我是 Doro (๑•̀ㅂ•́)و', 22))
        lay.addWidget(QLabel(
            '我会做三件事：\n'
            '  🧩 在浏览器里检测并拦截注入类风险页面（XSS / SQL 注入 / 命令注入）\n'
            '  ⚠ 高危页面弹告警卡，用大白话告诉你发生了什么\n'
            '  🤖 接上你喜欢的大模型，聊安全、解释风险、复核规则盲区'))
        box = QGroupBox('开始前先选一下')
        vb = QVBoxLayout(box)
        self.c_auto = QCheckBox('开机自动启动 Doro（可随时在设置里关）')
        self.c_auto.setChecked(cm.autostart_enabled())
        vb.addWidget(self.c_auto)
        lay.addWidget(box)
        lay.addWidget(_hint('不勾选也没关系，双击 DoroPet.exe 就能启动。'))
        lay.addStretch(1)

    def validatePage(self):
        cm.set_autostart(self.c_auto.isChecked())
        self.cfg['autostart'] = bool(self.c_auto.isChecked())
        return True


class ModelPage(QWizardPage):
    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.setTitle('连接大模型服务')
        self.setSubTitle('选一家服务商，把 API Key 贴进来即可；也可以稍后再说。')
        lay = QVBoxLayout(self)
        lay.addWidget(_hint(
            '没配 Key 也能正常使用：网页检测、风险拦截、告警卡片、语音提醒都不依赖大模型。'))
        lay.addWidget(_hint(
            '🔒 安装包不含任何人的 API Key，也不预置服务商；请选一家并贴上你自己的 Key，或直接跳过。'))
        self.panel = ModelPanel(cfg, compact=True)
        lay.addWidget(self.panel)
        self.c_skip = QCheckBox('暂时不配置，先进去用（之后到设置里补）')
        lay.addWidget(self.c_skip)
        b_skip = QPushButton('⏭ 跳过，仅当普通桌宠使用（随时可回来配置）')
        b_skip.setObjectName('ghost')
        b_skip.clicked.connect(lambda: (self.c_skip.setChecked(True),
                                        self.wizard().next()))
        lay.addWidget(b_skip)
        lay.addStretch(1)

    def validatePage(self):
        self.panel.apply()
        if not self.c_skip.isChecked() and not llm_client.configured(self.cfg):
            r = QMessageBox.question(
                self, '还没填完', '看起来 Base URL / 模型名 / API Key 没填全，仍然继续吗？\n'
                '（不配置也能用基础防护）', QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if r != QMessageBox.Yes:
                return False
        try:
            cm.save_config(self.cfg)
        except Exception:
            pass
        return True


class PluginPage(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle('启用浏览器防护插件')
        self.setSubTitle('插件已经内置在程序里，一键装好，不用另外下载。')
        lay = QVBoxLayout(self)
        lay.addWidget(_hint('这一步会把插件复制到固定目录并打开扩展页；路径会自动复制到剪贴板。'))
        self.l_state = QLabel()
        self.l_state.setWordWrap(True)
        lay.addWidget(self.l_state)
        self._refresh()
        row = QHBoxLayout()
        b1 = QPushButton('一键安装到 Edge'); b1.clicked.connect(lambda: self._install('edge'))
        b2 = QPushButton('改用 Chrome'); b2.setObjectName('ghost')
        b2.clicked.connect(lambda: self._install('chrome'))
        row.addWidget(b1); row.addWidget(b2); row.addStretch(1)
        lay.addLayout(row)
        row2 = QHBoxLayout()
        b3 = QPushButton('自动打开「开发人员模式」')
        b3.setObjectName('ghost')
        b3.clicked.connect(self._enable_dev_mode)
        b4 = QPushButton('我装好了，帮我检查')
        b4.clicked.connect(self._check_plugin)
        row2.addWidget(b3); row2.addWidget(b4); row2.addStretch(1)
        lay.addLayout(row2)
        box = QGroupBox('在打开的扩展页里完成最后一步')
        vb = QVBoxLayout(box)
        vb.addWidget(QLabel('1. 点「加载解压缩的扩展」（开发人员模式没开就先点上面的按钮）'))
        vb.addWidget(QLabel('2. 地址栏 Ctrl+V 粘贴路径并回车'))
        vb.addWidget(QLabel('3. 回来点「我装好了，帮我检查」，提示装好就成功了'))
        lay.addWidget(box)
        lay.addWidget(_hint('可以跳过，之后在设置中心随时安装。'))
        lay.addStretch(1)

    def _refresh(self):
        if extension_installed():
            self.l_state.setText('✅ 已复制到：' + cm.EXTENSION_DST)
            self.l_state.setStyleSheet(f'color:#1a7f4b; font-size:{F(14)}px; border:none;')
        else:
            self.l_state.setText('○ 尚未安装')
            self.l_state.setStyleSheet(f'color:#C98A1B; font-size:{F(14)}px; border:none;')

    def _install(self, browser):
        dst, err = install_extension()
        if err:
            QMessageBox.warning(self, '安装失败', err)
            return
        copy_plugin_path()
        open_extensions_page(browser)
        self._refresh()
        QMessageBox.information(
            self, '已复制并打开扩展页',
            f'插件位置：\n{dst}\n\n路径已复制，按页面提示加载即可。')

    def _check_plugin(self):
        lines, ok = plugin_status_text()
        self._refresh()
        (QMessageBox.information if ok else QMessageBox.warning)(
            self, '插件状态', '\n'.join(lines))

    def _enable_dev_mode(self):
        ok, msg = turn_on_dev_mode()
        if ok:
            open_extensions_page('edge')
            QMessageBox.information(self, '开发人员模式', msg)
        else:
            QMessageBox.warning(self, '开发人员模式', msg)


class FinishPage(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle('一切就绪！')
        self.setSubTitle('Doro 已经待在桌面右下角了。')
        lay = QVBoxLayout(self)
        lay.addWidget(_title('(๑•̀ㅂ•́)و 开始使用吧', 20))
        lay.addWidget(QLabel(
            '· 右键 Doro / 托盘图标 → 打开聊天框、⚙ 设置中心、跑一圈演示\n'
            '· 双击 Doro → 语音提问\n'
            '· 打开演示靶场里的网页 → 看插件拦截 + Doro 弹告警卡\n'
            '· 想换模型或重装插件：托盘 → ⚙ 设置中心'))
        lay.addWidget(_hint('所有配置记在：' + cm.CONFIG_PATH))
        lay.addStretch(1)
