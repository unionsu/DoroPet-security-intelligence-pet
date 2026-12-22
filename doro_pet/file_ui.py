# -*- coding: utf-8 -*-
"""文件管家界面（file_ui）

- FileCard：把文件拖给 Doro 后弹出的「文件体检卡」——是什么、里面有什么、
  有没有可疑点，可以直接打标签 / 写备注 / 交给 Defender 扫 / 移入回收站。
- FileHub：「文件管家」面板——找文件 / 清理 / 标注 / 备忘录四个页签。

界面只负责显示与收集用户确认；所有判断都在 file_assistant 里。
删除一律先弹确认，且只进回收站。
"""
import os
import threading
import time

from PyQt5.QtCore import Qt, QObject, pyqtSignal
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton, QVBoxLayout, QHBoxLayout,
    QFrame, QLineEdit, QTextBrowser, QTableWidget, QTableWidgetItem,
    QHeaderView, QCheckBox, QComboBox, QMessageBox, QTabWidget,
    QAbstractItemView, QDialog, QDialogButtonBox, QGroupBox, QGridLayout,
    QScrollArea,
)

import file_assistant as fa

PINK = '#FF9FC6'
DEEP = '#E074A0'
INK = '#2F3A46'
SOFT = '#FFF6F9'
VERDICT = {
    'danger': ('⛔ 高风险', '#E74C3C'),
    'suspicious': ('⚠ 有可疑点', '#E67E22'),
    'clean': ('✅ 没发现问题', '#27AE60'),
    'unknown': ('❓ 看不出来', '#7F8C8D'),
}
EXT_GROUPS = {
    '全部': (),
    'PDF': ('pdf',),
    'Word': ('doc', 'docx', 'docm'),
    'Excel': ('xls', 'xlsx', 'xlsm', 'csv'),
    'PPT': ('ppt', 'pptx', 'pptm'),
    '图片': ('png', 'jpg', 'jpeg', 'gif', 'bmp', 'webp'),
    '压缩包': ('zip', 'rar', '7z', 'tar', 'gz'),
    '视频': ('mp4', 'mkv', 'avi', 'mov', 'wmv'),
    '音频': ('mp3', 'wav', 'flac', 'm4a'),
    '程序': ('exe', 'msi', 'dll'),
}
SIZE_CHOICES = (('不限', 0), ('≥ 10 MB', 10 << 20), ('≥ 100 MB', 100 << 20),
                ('≥ 1 GB', 1 << 30))
DAY_CHOICES = (('不限', 0), ('最近 7 天', 7), ('最近 30 天', 30),
               ('最近一年', 365))


def _btn(text, primary=False, tip=''):
    b = QPushButton(text)
    b.setCursor(Qt.PointingHandCursor)
    if primary:
        b.setStyleSheet(
            'QPushButton{background:%s;color:white;border:none;border-radius:10px;'
            'padding:7px 16px;font-size:14px;font-weight:bold;}'
            'QPushButton:hover{background:%s;}' % (PINK, DEEP))
    else:
        b.setStyleSheet(
            'QPushButton{background:#FFE3EC;color:#C05B87;border:none;border-radius:10px;'
            'padding:7px 14px;font-size:14px;}'
            'QPushButton:hover{background:#FFC9DE;}')
    if tip:
        b.setToolTip(tip)
    return b


def _frame_style(bg='rgba(255,255,255,244)'):
    return ('QFrame{background:%s;border:2px solid %s;border-radius:16px;}' % (bg, PINK))


def _fmt_time(ts):
    try:
        return time.strftime('%Y-%m-%d %H:%M', time.localtime(ts))
    except Exception:
        return '-'


class Bridge(QObject):
    """后台线程 → 主线程的信号桥（HTTP / 扫描线程绝不能直接碰控件）。"""
    done = pyqtSignal(object)
    fail = pyqtSignal(str)
    progress = pyqtSignal(str)


def run_bg(bridge, fn, *args, **kwargs):
    def _wrap():
        try:
            bridge.done.emit(fn(*args, **kwargs))
        except Exception as e:                       # noqa: BLE001
            bridge.fail.emit(str(e))
    threading.Thread(target=_wrap, daemon=True).start()


class TagDialog(QDialog):
    """给一个文件选标签 + 写备注。"""

    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.setWindowTitle('标注文件')
        self.path = path
        cur = fa.get_tag(path)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel('文件：%s' % os.path.basename(path)))
        grid = QGridLayout()
        self.boxes = {}
        for i, t in enumerate(fa.PRESET_TAGS):
            cb = QCheckBox(t)
            cb.setChecked(t in (cur.get('tags') or []))
            self.boxes[t] = cb
            grid.addWidget(cb, i // 3, i % 3)
        lay.addLayout(grid)
        lay.addWidget(QLabel('备注：'))
        self.note = QLineEdit(cur.get('note') or '')
        self.note.setPlaceholderText('例如：报销单，年底前要交')
        lay.addWidget(self.note)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText('保存')
        box.button(QDialogButtonBox.Cancel).setText('取消')
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

    def values(self):
        tags = [t for t, cb in self.boxes.items() if cb.isChecked()]
        return tags, self.note.text().strip()


# ==================================================================== 体检卡
class FileCard(QWidget):
    def __init__(self, pet):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.pet = pet
        self.infos = []
        self.index = 0
        self.bridge = Bridge()
        self.bridge.done.connect(self._on_result)
        self.bridge.fail.connect(self._on_fail)
        self.bridge.progress.connect(self._on_progress)
        self.font_px = 14
        self.build_ui()

    # ---- 布局 ----
    def build_ui(self):
        self.frame = QFrame()
        self.frame.setFixedSize(560, 520)
        self.frame.setStyleSheet(_frame_style())
        lay = QVBoxLayout(self.frame)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(8)

        head = QHBoxLayout()
        self.title = QLabel('📄 文件体检')
        self.title.setStyleSheet('border:none;color:%s;font-size:17px;font-weight:bold;' % DEEP)
        self.badge = QLabel('')
        self.badge.setStyleSheet('border:none;color:white;border-radius:10px;'
                                 'padding:3px 10px;font-size:13px;')
        self.close_btn = QPushButton('×')
        self.close_btn.setFixedSize(32, 30)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setStyleSheet(
            'QPushButton{background:transparent;border:none;color:#C9A0B4;font-size:22px;'
            'font-weight:bold;}QPushButton:hover{background:#FFD3E3;color:#C0392B;'
            'border-radius:12px;}')
        self.close_btn.clicked.connect(self.hide)
        head.addWidget(self.title)
        head.addStretch(1)
        head.addWidget(self.badge)
        head.addWidget(self.close_btn)
        lay.addLayout(head)

        self.picker = QComboBox()
        self.picker.setStyleSheet(
            'QComboBox{border:1px solid %s;border-radius:8px;padding:4px 8px;'
            'background:white;font-size:13px;}' % PINK)
        self.picker.currentIndexChanged.connect(self._on_pick)
        self.picker.hide()
        lay.addWidget(self.picker)

        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(False)
        lay.addWidget(self.view, 1)

        tag_row = QHBoxLayout()
        tag_row.setSpacing(4)
        lbl = QLabel('标签')
        lbl.setStyleSheet('border:none;color:#8A8F98;font-size:13px;')
        tag_row.addWidget(lbl)
        self.tag_boxes = {}
        for t in fa.PRESET_TAGS:
            cb = QCheckBox(t)
            cb.setStyleSheet(
                'QCheckBox{border:none;font-size:13px;color:%s;}'
                'QCheckBox::indicator{width:15px;height:15px;}' % fa.TAG_COLORS.get(t, INK))
            self.tag_boxes[t] = cb
            tag_row.addWidget(cb)
        tag_row.addStretch(1)
        lay.addLayout(tag_row)

        note_row = QHBoxLayout()
        self.note = QLineEdit()
        self.note.setPlaceholderText('给它留句备注（回车或点「保存标注」生效）')
        self.note.setStyleSheet(
            'QLineEdit{border:1px solid %s;border-radius:10px;padding:7px 10px;'
            'font-size:13px;background:white;}' % PINK)
        self.note.returnPressed.connect(self._save_tags)
        b_save = _btn('保存标注')
        b_save.clicked.connect(self._save_tags)
        note_row.addWidget(self.note, 1)
        note_row.addWidget(b_save)
        lay.addLayout(note_row)

        act = QHBoxLayout()
        act.setSpacing(6)
        self.b_def = _btn('🛡 用 Defender 扫一遍', tip='调用 Windows 自带杀毒扫这个文件（只检测，不处置）')
        self.b_def.clicked.connect(self._defender)
        self.b_open = _btn('📂 所在文件夹')
        self.b_open.clicked.connect(self._open_folder)
        self.b_url = _btn('🔗 分析里面的网址')
        self.b_url.clicked.connect(self._analyze_url)
        self.b_del = _btn('🗑 移入回收站')
        self.b_del.clicked.connect(self._recycle)
        for b in (self.b_def, self.b_open, self.b_url, self.b_del):
            act.addWidget(b)
        act.addStretch(1)
        lay.addLayout(act)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.frame)
        self._apply_font(self.font_px)

    def _apply_font(self, px):
        self.font_px = int(px)
        self.view.setStyleSheet(
            'QTextBrowser{border:none;background:%s;border-radius:12px;'
            'font-size:%dpx;color:%s;padding:10px;}' % (SOFT, self.font_px, INK))

    def set_font(self, px):
        self._apply_font(px)

    def apply_scale(self, scale=1.0):
        s = max(0.6, min(2.0, float(scale)))
        scr = QApplication.desktop().availableGeometry()
        self.frame.setFixedSize(min(int(560 * s), scr.width() - 60),
                                min(int(520 * s), scr.height() - 100))

    # ---- 数据 ----
    def show_files(self, paths):
        paths = [p for p in (paths or []) if p]
        if not paths:
            return
        self.infos = []
        self.index = 0
        self.view.setHtml('<p style="color:#8A8F98">Doro 正在看这个文件…</p>')
        self.title.setText('📄 文件体检（%d 个）' % len(paths) if len(paths) > 1
                           else '📄 文件体检')
        self.picker.clear()
        for p in paths:
            self.picker.addItem(os.path.basename(p))
        self.picker.setVisible(len(paths) > 1)
        self.badge.setText('')
        self.b_def.setEnabled(False)
        self.show()
        self.raise_()
        self.place_near_pet()
        cfg = getattr(self.pet, 'cfg', None) or {}
        run_bg(self.bridge, lambda: [fa.inspect_file(p, deep=True, cfg=cfg) for p in paths])

    def _on_done(self, infos):
        self.infos = infos or []
        if not self.infos:
            self.view.setHtml('<p style="color:#8A8F98">没有可看的文件</p>')
            return
        self.index = min(self.index, len(self.infos) - 1)
        self.b_def.setEnabled(True)
        self._render()

    def _on_fail(self, msg):
        self.view.setHtml('<p style="color:#C0392B">体检失败：%s</p>' % msg)

    def _on_progress(self, msg):
        self.view.append('<p style="color:#8A8F98">%s</p>' % msg)

    def _on_pick(self, i):
        if 0 <= i < len(self.infos):
            self.index = i
            self._render()

    def current(self):
        if 0 <= self.index < len(self.infos):
            return self.infos[self.index]
        return None

    def _render(self):
        info = self.current()
        if not info:
            return
        label, color = VERDICT.get(info.get('verdict'), VERDICT['unknown'])
        self.badge.setText(label)
        self.badge.setStyleSheet(
            'border:none;color:white;background:%s;border-radius:10px;'
            'padding:3px 10px;font-size:13px;' % color)
        self.title.setText('📄 %s' % (info['name'][:28] + ('…' if len(info['name']) > 28 else '')))
        html = []
        html.append('<p style="margin:0 0 6px 0"><b>这是什么</b></p>')
        for line in info.get('explain') or []:
            html.append('<p style="margin:2px 0;color:%s">%s</p>'
                        % (INK, _esc(line).replace('\n', '<br>')))
        findings = info.get('findings') or []
        if findings:
            html.append('<p style="margin:10px 0 4px 0"><b>查毒结果</b></p>')
            for f in findings:
                c = {'high': '#C0392B', 'medium': '#D35400', 'low': '#7F8C8D',
                     'info': '#7F8C8D'}.get(f['level'], INK)
                icon = {'high': '⛔', 'medium': '⚠', 'low': '·', 'info': 'ℹ'}.get(
                    f['level'], '·')
                html.append('<p style="margin:3px 0;color:%s">%s <b>%s</b>：%s</p>'
                            % (c, icon, _esc(f['title']), _esc(f['detail'])))
        else:
            html.append('<p style="margin:10px 0 4px 0"><b>查毒结果</b></p>'
                        '<p style="margin:2px 0;color:#27AE60">本地规则没发现问题'
                        '（不代表绝对安全，重要文件请再用 Defender 扫一遍）。</p>')
        if info.get('sha256'):
            html.append('<p style="margin:10px 0 0 0;color:#8A8F98;font-size:12px">'
                        'SHA256：%s…</p>' % info['sha256'][:32])
        if info.get('scan'):
            s = info['scan']
            c = {'threat': '#C0392B', 'clean': '#27AE60'}.get(s.get('verdict'), '#7F8C8D')
            html.append('<p style="margin:8px 0 0 0;color:%s"><b>Defender：</b>%s</p>'
                        % (c, _esc(s.get('detail', ''))))
        if info.get('vt'):
            v = info['vt']
            html.append('<p style="margin:4px 0 0 0;color:#8A8F98;font-size:12px">'
                        'VirusTotal（只查哈希）：%s</p>' % _esc(v.get('detail') or
                                                             v.get('error') or ''))
        self.view.setHtml(''.join(html))
        self.view.verticalScrollBar().setValue(0)
        for t, cb in self.tag_boxes.items():
            cb.blockSignals(True)
            cb.setChecked(t in (info.get('tags') or []))
            cb.blockSignals(False)
        self.note.setText(info.get('note') or '')
        urls = (info.get('text') or {}).get('urls') or []
        self.b_url.setVisible(bool(urls))

    # ---- 动作 ----
    def _save_tags(self):
        info = self.current()
        if not info:
            return
        tags = [t for t, cb in self.tag_boxes.items() if cb.isChecked()]
        fa.set_tags(info['path'], tags, self.note.text().strip())
        info['tags'] = tags
        info['note'] = self.note.text().strip()
        self._on_progress('已保存标注：%s' % ('、'.join(tags) or '（无标签）'))

    def _open_folder(self):
        info = self.current()
        if not info:
            return
        try:
            os.startfile(os.path.dirname(info['path']))
        except Exception:
            pass

    def _analyze_url(self):
        info = self.current()
        urls = (info.get('text') or {}).get('urls') if info else None
        if urls and hasattr(self.pet, 'analyze_text'):
            self.pet.analyze_text(urls[0])

    def _defender(self):
        info = self.current()
        if not info:
            return
        self.b_def.setEnabled(False)
        self._on_progress('正在调用 Windows Defender 扫描，文件大的话要等一会儿…')
        path = info['path']
        run_bg(self.bridge, lambda: ('scan', path, fa.defender_scan(path)))

    def _recycle(self):
        info = self.current()
        if not info:
            return
        ans = QMessageBox.question(
            self, '移入回收站',
            '把「%s」移入回收站？\n\n进回收站后还能恢复，确认不需要再清空。'
            % info['name'],
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            return
        for p, ok, msg in fa.recycle([info['path']]):
            self._on_progress(('✅ ' if ok else '⛔ ') + '%s：%s'
                              % (os.path.basename(p), msg))
            if ok:
                self.infos.pop(self.index)
                self.picker.removeItem(self.index)
                if self.infos:
                    self._render()
                else:
                    self.hide()

    def _on_scan_done(self, path, res):
        for info in self.infos:
            if info['path'] == path:
                info['scan'] = res
        self.b_def.setEnabled(True)
        if res.get('verdict') == 'threat':
            for info in self.infos:
                if info['path'] == path:
                    info['findings'].append({'level': 'high', 'title': 'Defender 报毒',
                                             'detail': res.get('detail', '')})
                    info['verdict'] = 'danger'
                    info['verdict_text'] = '高风险，建议不要运行'
        self._render()

    def place_near_pet(self):
        pet = self.pet
        if pet is None:
            return
        try:
            scr = QApplication.desktop().availableGeometry(pet)
            g = pet.geometry()
            w, h = self.width(), self.height()
            x = g.right() + 14
            if x + w > scr.right() - 8:
                x = g.left() - w - 14
            x = max(scr.left() + 8, min(x, scr.right() - w - 8))
            y = max(scr.top() + 8, min(g.center().y() - h // 2, scr.bottom() - h - 8))
            self.move(x, y)
        except Exception:
            pass

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.hide()
        else:
            super().keyPressEvent(e)

    def _on_result(self, payload):     # 兼容扫描结果与体检结果两种回传
        if isinstance(payload, tuple) and payload and payload[0] == 'scan':
            self._on_scan_done(payload[1], payload[2])
        else:
            self._on_done(payload)


def _esc(text):
    return (str(text).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;'))


def _toggle_all(hub, cat_id):
    """某个分类：全选 / 再点一次全不选。"""
    pair = getattr(hub, '_cat_tables', {}).get(cat_id)
    if not pair:
        return
    tbl, items = pair
    target = Qt.Checked
    for i in range(len(items)):
        cell = tbl.item(i, 0)
        if cell is not None and cell.checkState() == Qt.Checked:
            target = Qt.Unchecked
            break
    for i in range(len(items)):
        cell = tbl.item(i, 0)
        if cell is not None:
            cell.setCheckState(target)


# ==================================================================== 文件管家
class FileHub(QWidget):
    def __init__(self, pet):
        super().__init__(None, Qt.Window)
        self.pet = pet
        self.setWindowTitle('Doro 文件管家')
        self.resize(900, 620)
        self.setStyleSheet('QWidget{font-family:"Microsoft YaHei UI","Microsoft YaHei";}'
                           'QGroupBox{border:1px solid #F6C6DC;border-radius:10px;'
                           'margin-top:8px;padding-top:8px;}'
                           'QGroupBox::title{color:%s;}' % DEEP)
        self.bridge = Bridge()
        self.bridge.done.connect(self._on_bg)
        self.bridge.fail.connect(lambda m: self.status.setText('出错了：' + m))
        self.bridge.progress.connect(lambda m: self.status.setText(m))
        self._cancel = False
        self._job = ''
        self._results = []
        self._cleanup = None
        self.build_ui()

    def build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        # 状态栏要先建：各个页签初始化时会往里写提示
        self.status = QLabel('就绪。找文件、清理、标注、备忘录都在这里。')
        self.status.setStyleSheet('color:#8A8F98;font-size:13px;')
        self.tabs = QTabWidget()
        self.tabs.setStyleSheet(
            'QTabBar::tab{background:#FFE3EC;color:#C05B87;padding:8px 18px;'
            'border-top-left-radius:8px;border-top-right-radius:8px;margin-right:4px;}'
            'QTabBar::tab:selected{background:%s;color:white;}' % PINK)
        self.tabs.addTab(self._page_search(), '🔍 找文件')
        self.tabs.addTab(self._page_clean(), '🧹 清理')
        self.tabs.addTab(self._page_tags(), '🏷 标注')
        self.tabs.addTab(self._page_memo(), '📝 备忘录')
        lay.addWidget(self.tabs, 1)
        lay.addWidget(self.status)

    # ---------------- 找文件 ----------------
    def _page_search(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        row = QHBoxLayout()
        self.kw = QLineEdit()
        self.kw.setPlaceholderText('文件名里有什么（留空 = 列出全部）')
        self.kw.returnPressed.connect(self.do_search)
        self.c_ext = QComboBox()
        self.c_ext.addItems(list(EXT_GROUPS))
        self.c_size = QComboBox()
        self.c_size.addItems([s[0] for s in SIZE_CHOICES])
        self.c_days = QComboBox()
        self.c_days.addItems([d[0] for d in DAY_CHOICES])
        b = _btn('搜索', primary=True)
        b.clicked.connect(self.do_search)
        for w in (self.kw, self.c_ext, self.c_size, self.c_days):
            w.setStyleSheet('border:1px solid %s;border-radius:8px;padding:6px 8px;'
                            'background:white;' % PINK)
        row.addWidget(self.kw, 1)
        row.addWidget(self.c_ext)
        row.addWidget(self.c_size)
        row.addWidget(self.c_days)
        row.addWidget(b)
        lay.addLayout(row)

        self.t_search = _table(['名称', '大小', '修改时间', '标签', '路径'])
        self.t_search.doubleClicked.connect(self._search_open)
        lay.addWidget(self.t_search, 1)

        act = QHBoxLayout()
        b1 = _btn('📂 打开所在文件夹')
        b1.clicked.connect(self._search_open)
        b2 = _btn('🩺 让 Doro 体检这个文件')
        b2.clicked.connect(self._search_inspect)
        b3 = _btn('🏷 打标签 / 写备注')
        b3.clicked.connect(self._search_tag)
        b4 = _btn('🗑 移入回收站')
        b4.clicked.connect(self._search_recycle)
        for b_ in (b1, b2, b3, b4):
            act.addWidget(b_)
        act.addStretch(1)
        lay.addLayout(act)
        return page

    def do_search(self):
        kw = self.kw.text().strip()
        exts = EXT_GROUPS.get(self.c_ext.currentText(), ())
        min_size = SIZE_CHOICES[self.c_size.currentIndex()][1]
        days = DAY_CHOICES[self.c_days.currentIndex()][1]
        self.status.setText('正在找…')
        self._job = 'search'
        self._cancel = False

        def work():
            def prog(n, p):
                self.bridge.progress.emit('已看过 %d 个文件…' % n)
            res = fa.search(kw, exts=exts, min_size=min_size, days=days or None,
                            cancel=lambda: self._cancel, progress=prog)
            return ('search', res)
        run_bg(self.bridge, work)

    def apply_query(self, keyword='', exts=(), days=None, min_size=0):
        """对话里说「找一下 xxx」时用：把解析出来的条件填进控件并开搜。"""
        self.kw.setText(keyword or '')
        if exts:
            want = tuple(e.lower().lstrip('.') for e in exts)
            for name, group in EXT_GROUPS.items():
                if group and set(want) <= set(group):
                    self.c_ext.setCurrentText(name)
                    break
        if min_size:
            idx = 0
            for i, (_label, size) in enumerate(SIZE_CHOICES):
                if min_size >= size > 0:
                    idx = i
            self.c_size.setCurrentIndex(idx)
        if days:
            idx = 0
            for i, (_label, d) in enumerate(DAY_CHOICES):
                if d and days <= d:
                    idx = i
                    break
            else:
                idx = len(DAY_CHOICES) - 1
            self.c_days.setCurrentIndex(idx)
        self.do_search()

    def _fill_search(self, res):
        self._results = res
        t = self.t_search
        t.setRowCount(len(res))
        for i, r in enumerate(res):
            tag = fa.get_tag(r['path'])
            cells = [r['name'], fa.human_size(r['size']), _fmt_time(r['mtime']),
                     '、'.join(tag.get('tags') or []), r['path']]
            for j, v in enumerate(cells):
                item = QTableWidgetItem(str(v))
                if j == 1:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                t.setItem(i, j, item)
        self.status.setText('找到 %d 个文件（只列前 300 个）' % len(res))

    def _search_sel(self):
        i = self.t_search.currentRow()
        if 0 <= i < len(self._results):
            return self._results[i]
        return None

    def _search_open(self):
        r = self._search_sel()
        if r:
            try:
                os.startfile(os.path.dirname(r['path']))
            except Exception:
                pass

    def _search_inspect(self):
        r = self._search_sel()
        if r and hasattr(self.pet, 'inspect_files'):
            self.pet.inspect_files([r['path']])

    def _search_tag(self):
        r = self._search_sel()
        if not r:
            return
        dlg = TagDialog(r['path'], self)
        if dlg.exec_() == QDialog.Accepted:
            tags, note = dlg.values()
            fa.set_tags(r['path'], tags, note)
            self._fill_search(self._results)
            self._fill_tags()

    def _search_recycle(self):
        r = self._search_sel()
        if not r:
            return
        if QMessageBox.question(
                self, '移入回收站',
                '把「%s」（%s）移入回收站？' % (r['name'], fa.human_size(r['size'])),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        for p, ok, msg in fa.recycle([r['path']]):
            self.status.setText(('✅ ' if ok else '⛔ ') + '%s：%s'
                                % (os.path.basename(p), msg))
        self.do_search()

    # ---------------- 清理 ----------------
    def _page_clean(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        top = QHBoxLayout()
        b_scan = _btn('🔍 重新扫描', primary=True)
        b_scan.clicked.connect(self.do_scan)
        tip = QLabel('只列出「可以清的东西」，不会自动删。勾选后点下方按钮，'
                     '文件只进回收站，随时能恢复。')
        tip.setStyleSheet('color:#8A8F98;font-size:13px;')
        top.addWidget(b_scan)
        top.addWidget(tip, 1)
        lay.addLayout(top)

        self.clean_box = QVBoxLayout()
        holder = QWidget()
        holder.setLayout(self.clean_box)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(holder)
        lay.addWidget(scroll, 1)

        act = QHBoxLayout()
        b_del = _btn('🗑 把勾选的移入回收站')
        b_del.clicked.connect(self._clean_recycle)
        b_bin = _btn('♻ 清空回收站…')
        b_bin.clicked.connect(self._clean_bin)
        act.addWidget(b_del)
        act.addWidget(b_bin)
        act.addStretch(1)
        lay.addLayout(act)
        return page

    def do_scan(self):
        self.status.setText('正在扫描，文件多的话要等一会儿…')
        self._job = 'clean'
        self._cancel = False
        run_bg(self.bridge, lambda: ('clean', fa.scan_cleanup(cancel=lambda: self._cancel)))

    def _fill_clean(self, scan):
        self._cleanup = scan
        while self.clean_box.count():
            it = self.clean_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self._cat_tables = {}
        for cat in scan['categories']:
            box = QGroupBox('%s　·　%d 项　·　%s' %
                            (cat['title'], cat.get('count', 0), fa.human_size(cat['total'])))
            v = QVBoxLayout(box)
            head_row = QHBoxLayout()
            desc = QLabel(cat['desc'])
            desc.setStyleSheet('color:#8A8F98;font-size:12px;')
            head_row.addWidget(desc, 1)
            if cat['id'] != 'recycle_bin':
                b_all = _btn('全选')
                b_all.setFixedHeight(26)
                b_all.clicked.connect(lambda _=False, _c=cat['id']: _toggle_all(self, _c))
                head_row.addWidget(b_all)
            v.addLayout(head_row)
            if cat['id'] == 'recycle_bin':
                v.addWidget(QLabel('回收站里有 %d 个项目，共 %s。'
                                   % (cat.get('count', 0), fa.human_size(cat['total']))))
                self.clean_box.addWidget(box)
                continue
            tbl = _table(['✓', '名称', '大小', '为什么可以清'], stretch_cols=(3,))
            tbl.setColumnWidth(0, 30)
            items = cat['items'][:200]
            tbl.setRowCount(len(items))
            rh = tbl.sizeHintForRow(0) if items else 30
            tbl.setFixedHeight(min(320, 40 + rh * max(1, len(items))))
            for i, it in enumerate(items):
                chk = QTableWidgetItem()
                chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
                chk.setCheckState(Qt.Unchecked)
                tbl.setItem(i, 0, chk)
                tbl.setItem(i, 1, QTableWidgetItem(os.path.basename(it['path'])))
                size = QTableWidgetItem(fa.human_size(it['size']))
                size.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                tbl.setItem(i, 2, size)
                tbl.setItem(i, 3, QTableWidgetItem(it['reason']))
                tbl.setToolTip(it['path'])
            v.addWidget(tbl)
            self._cat_tables[cat['id']] = (tbl, items)
            self.clean_box.addWidget(box)
        self.status.setText('扫描完成：全部加起来约 %s。勾选后可以移入回收站。'
                            % fa.human_size(scan['total']))

    def _clean_recycle(self):
        if not self._cleanup:
            return
        picked = []
        for cat_id, (tbl, items) in self._cat_tables.items():
            for i, it in enumerate(items):
                cell = tbl.item(i, 0)
                if cell is not None and cell.checkState() == Qt.Checked:
                    picked.append(it['path'])
        if not picked:
            QMessageBox.information(self, '清理', '先在列表里勾选要清理的文件。')
            return
        total = sum(os.path.getsize(p) for p in picked if os.path.exists(p))
        if QMessageBox.question(
                self, '确认清理',
                '把勾选的 %d 个文件（共 %s）移入回收站？\n\n'
                '进回收站后还能恢复；如果误删了，去回收站里还原即可。'
                % (len(picked), fa.human_size(total)),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        res = fa.recycle(picked)
        ok = sum(1 for _p, o, _m in res if o)
        bad = [m for _p, o, m in res if not o]
        self.status.setText('已移入回收站 %d 个，失败 %d 个%s'
                            % (ok, len(bad), ('：' + bad[0]) if bad else ''))
        self.do_scan()

    def _clean_bin(self):
        if QMessageBox.question(
                self, '清空回收站',
                '清空回收站后文件无法恢复，确定吗？',
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        ok, why = fa.empty_recycle_bin()
        self.status.setText('回收站已清空' if ok else ('清空失败：' + why))
        self.do_scan()

    # ---------------- 标注 ----------------
    def _page_tags(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        row = QHBoxLayout()
        row.addWidget(QLabel('按标签看：'))
        self.c_tag = QComboBox()
        self.c_tag.addItems(['全部'] + list(fa.PRESET_TAGS))
        self.c_tag.currentIndexChanged.connect(self._fill_tags)
        self.c_tag.setStyleSheet('border:1px solid %s;border-radius:8px;padding:6px 8px;'
                                 'background:white;' % PINK)
        row.addWidget(self.c_tag)
        row.addStretch(1)
        b_prune = _btn('🧹 清掉失效标注')
        b_prune.clicked.connect(self._prune_tags)
        row.addWidget(b_prune)
        lay.addLayout(row)
        self.t_tags = _table(['名称', '标签', '备注', '状态', '路径'])
        lay.addWidget(self.t_tags, 1)
        act = QHBoxLayout()
        b1 = _btn('📂 打开所在文件夹')
        b1.clicked.connect(self._tag_open)
        b2 = _btn('✏ 修改标注')
        b2.clicked.connect(self._tag_edit)
        b3 = _btn('🗑 删除标注')
        b3.clicked.connect(self._tag_delete)
        for b in (b1, b2, b3):
            act.addWidget(b)
        act.addStretch(1)
        lay.addLayout(act)
        self._fill_tags()
        return page

    def _tag_rows(self):
        tag = self.c_tag.currentText()
        return fa.list_tagged(None if tag == '全部' else tag)

    def _fill_tags(self):
        rows = self._tag_rows()
        self._tagged = rows
        t = self.t_tags
        t.setRowCount(len(rows))
        for i, r in enumerate(rows):
            cells = [r['name'], '、'.join(r['tags']), r['note'],
                     '在' if r['exists'] else '已丢失', r['path']]
            for j, v in enumerate(cells):
                item = QTableWidgetItem(str(v))
                if j == 3 and not r['exists']:
                    item.setForeground(QColor('#C0392B'))
                t.setItem(i, j, item)
        if not rows:
            self.status.setText('还没有标注。把文件拖给 Doro，或在「找文件」里选中后点「打标签」。')

    def _tag_sel(self):
        i = self.t_tags.currentRow()
        if 0 <= i < len(getattr(self, '_tagged', [])):
            return self._tagged[i]
        return None

    def _tag_open(self):
        r = self._tag_sel()
        if r and r['exists']:
            try:
                os.startfile(os.path.dirname(r['path']))
            except Exception:
                pass

    def _tag_edit(self):
        r = self._tag_sel()
        if not r:
            return
        dlg = TagDialog(r['path'], self)
        if dlg.exec_() == QDialog.Accepted:
            tags, note = dlg.values()
            fa.set_tags(r['path'], tags, note)
            self._fill_tags()

    def _tag_delete(self):
        r = self._tag_sel()
        if r:
            fa.clear_tag(r['path'])
            self._fill_tags()

    def _prune_tags(self):
        n = fa.prune_tags()
        self.status.setText('清掉了 %d 条失效标注' % n)
        self._fill_tags()

    # ---------------- 备忘录 ----------------
    def _page_memo(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        row = QHBoxLayout()
        self.memo_in = QLineEdit()
        self.memo_in.setPlaceholderText('随手记一条，回车添加')
        self.memo_in.returnPressed.connect(self._memo_add)
        self.memo_in.setStyleSheet('border:1px solid %s;border-radius:8px;padding:7px 10px;'
                                   'background:white;' % PINK)
        self.c_remind = QComboBox()
        self.c_remind.addItems(['不提醒', '10 分钟后', '1 小时后', '明天这个时候'])
        self.c_remind.setStyleSheet('border:1px solid %s;border-radius:8px;padding:6px 8px;'
                                    'background:white;' % PINK)
        b = _btn('添加', primary=True)
        b.clicked.connect(self._memo_add)
        row.addWidget(self.memo_in, 1)
        row.addWidget(self.c_remind)
        row.addWidget(b)
        lay.addLayout(row)
        self.t_memo = _table(['置顶', '完成', '内容', '提醒时间'])
        self.t_memo.cellChanged.connect(self._memo_cell)
        lay.addWidget(self.t_memo, 1)
        act = QHBoxLayout()
        b1 = _btn('📌 置顶 / 取消')
        b1.clicked.connect(self._memo_pin)
        b2 = _btn('🗑 删除这条')
        b2.clicked.connect(self._memo_del)
        for b_ in (b1, b2):
            act.addWidget(b_)
        act.addStretch(1)
        lay.addLayout(act)
        self._fill_memos()
        return page

    def _memo_add(self):
        text = self.memo_in.text().strip()
        if not text:
            return
        idx = self.c_remind.currentIndex()
        remind = None
        if idx == 1:
            remind = time.time() + 600
        elif idx == 2:
            remind = time.time() + 3600
        elif idx == 3:
            remind = time.time() + 86400
        fa.add_memo(text, remind_at=remind)
        self.memo_in.clear()
        self._fill_memos()

    def _fill_memos(self):
        self._memos = fa.sorted_memos()
        t = self.t_memo
        t.blockSignals(True)
        t.setRowCount(len(self._memos))
        for i, m in enumerate(self._memos):
            pin = QTableWidgetItem('📌' if m.get('pinned') else '')
            pin.setTextAlignment(Qt.AlignCenter)
            done = QTableWidgetItem()
            done.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            done.setCheckState(Qt.Checked if m.get('done') else Qt.Unchecked)
            txt = QTableWidgetItem(m.get('text', ''))
            if m.get('done'):
                f = QFont()
                f.setStrikeOut(True)
                txt.setFont(f)
                txt.setForeground(QColor('#B0B0B0'))
            remind = QTableWidgetItem(_fmt_time(m['remind_at']) if m.get('remind_at') else '')
            t.setItem(i, 0, pin)
            t.setItem(i, 1, done)
            t.setItem(i, 2, txt)
            t.setItem(i, 3, remind)
        t.blockSignals(False)
        if not self._memos:
            self.status.setText('还没有备忘。也可以直接跟 Doro 说「记一下 xxx」。')

    def _memo_cell(self, row, col):
        if col != 1 or row >= len(getattr(self, '_memos', [])):
            return
        m = self._memos[row]
        fa.update_memo(m['id'], done=self.t_memo.item(row, 1).checkState() == Qt.Checked)
        self._fill_memos()

    def _memo_pin(self):
        i = self.t_memo.currentRow()
        if 0 <= i < len(getattr(self, '_memos', [])):
            m = self._memos[i]
            fa.update_memo(m['id'], pinned=not m.get('pinned'))
            self._fill_memos()

    def _memo_del(self):
        i = self.t_memo.currentRow()
        if 0 <= i < len(getattr(self, '_memos', [])):
            fa.delete_memo(self._memos[i]['id'])
            self._fill_memos()

    # ---------------- 后台回传 ----------------
    def _on_bg(self, payload):
        kind, data = payload if isinstance(payload, tuple) else ('', payload)
        if kind == 'search':
            self._fill_search(data)
        elif kind == 'clean':
            self._fill_clean(data)
        self.status.setText(self.status.text())

    def open_tab(self, name):
        idx = {'search': 0, 'clean': 1, 'tags': 2, 'memo': 3}.get(name, 0)
        self.tabs.setCurrentIndex(idx)
        if name == 'tags':
            self._fill_tags()
        elif name == 'memo':
            self._fill_memos()
        elif name == 'clean' and not self._cleanup:
            self.do_scan()
        self.status.setText({
            'search': '找文件：输入名称的一部分，或按类型 / 大小 / 时间筛选。',
            'clean': '清理：只列清单，不自动删；勾选后移入回收站，随时能恢复。',
            'tags': '标注：给文件打标签、写备注，以后按标签就能翻出来。',
            'memo': '备忘录：随手记一条，到点会提醒你。',
        }.get(name, ''))
        self.show()
        self.raise_()
        self.activateWindow()


def _table(headers, stretch_cols=(0,)):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.verticalHeader().setVisible(False)
    t.setAlternatingRowColors(True)
    t.setStyleSheet('QTableWidget{border:1px solid #F6C6DC;border-radius:8px;'
                    'gridline-color:#FCE4EE;background:white;}'
                    'QHeaderView::section{background:#FFE3EC;color:#C05B87;border:none;'
                    'padding:6px;}')
    t.setTextElideMode(Qt.ElideRight)
    t.setWordWrap(False)
    t.horizontalHeader().setFixedHeight(32)
    t.verticalHeader().setDefaultSectionSize(30)
    hh = t.horizontalHeader()
    hh.setSectionResizeMode(QHeaderView.ResizeToContents)
    hh.setStretchLastSection(True)
    for i in stretch_cols:
        if 0 <= i < len(headers):
            hh.setSectionResizeMode(i, QHeaderView.Stretch)
    return t

