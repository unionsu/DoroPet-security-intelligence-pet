# -*- coding: utf-8 -*-
"""Doro 增强包界面：独立面板，不改设置中心原有 11 个页签。

所有耗时活儿放后台线程，结果用信号回主线程刷新；窗口不置顶。
"""
import json
import os
import threading

from PyQt5.QtCore import Qt, QObject, pyqtSignal
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QTabWidget, QWidget,
                             QPushButton, QLabel, QTableWidget, QTableWidgetItem,
                             QPlainTextEdit, QLineEdit, QComboBox, QFileDialog,
                             QMessageBox, QHeaderView, QCheckBox, QProgressBar,
                             QAbstractItemView)

import doro_plus as dp
import doro_rivals as rv
import file_assistant as fa


class _Bridge(QObject):
    done = pyqtSignal(object)
    fail = pyqtSignal(str)


def _bg(sig, fn, *args):
    def run():
        try:
            sig.done.emit(fn(*args))
        except Exception as e:
            sig.fail.emit(str(e))
    threading.Thread(target=run, daemon=True).start()


def _table(headers, widths=()):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setAlternatingRowColors(True)
    t.verticalHeader().setVisible(False)
    h = t.horizontalHeader()
    for i, w in enumerate(widths):
        h.setSectionResizeMode(i, QHeaderView.Fixed)
        t.setColumnWidth(i, w)
    if not widths:
        h.setSectionResizeMode(QHeaderView.Stretch)
    else:
        h.setSectionResizeMode(len(headers) - 1, QHeaderView.Stretch)
    return t


def _row(t, cells):
    r = t.rowCount()
    t.insertRow(r)
    for c, v in enumerate(cells):
        t.setItem(r, c, QTableWidgetItem(str(v)))
    return r


def _btn(text, fn, tip=''):
    b = QPushButton(text)
    b.clicked.connect(fn)
    if tip:
        b.setToolTip(tip)
    return b


class PlusPanel(QDialog):
    """托盘「✨ 新功能面板…」打开的主窗口。"""

    def __init__(self, pet=None, parent=None):
        super().__init__(parent)
        self.pet = pet
        self.setWindowTitle('Doro · 新功能面板（v2.9.9）')
        self.resize(880, 620)
        self.plan = None
        self.clean_advice = None
        self.infos = []
        lay = QVBoxLayout(self)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs)
        for title, make in (
            ('📦 整理下载', self._tab_organize),
            ('🧹 清理 / 后悔药', self._tab_cleanup),
            ('🩺 批量体检', self._tab_inspect),
            ('📊 周报 / 统计', self._tab_stats),
            ('🧠 记忆 / 保险箱', self._tab_memory),
            ('⏰ 定时 / 启动项', self._tab_sched),
            ('📷 截图问 Doro', self._tab_shot),
            ('🛡 竞品增强', self._tab_rivals),
        ):
            w = QWidget()
            make(w)
            self.tabs.addTab(w, title)
        self.status = QLabel('就绪。所有删除/移动都可逆。')
        lay.addWidget(self.status)
        self.sig = _Bridge()
        self.sig.done.connect(self._on_done)
        self.sig.fail.connect(lambda m: self._say('出错了：' + m))

    def _say(self, msg):
        self.status.setText(str(msg)[:400])
        if self.pet is not None and hasattr(self.pet, 'tray'):
            try:
                self.pet.tray.showMessage('Doro 新功能', str(msg)[:200], 0, 3000)
            except Exception:
                pass

    def _notify(self, msg):
        if self.pet is not None and hasattr(self.pet, 'speak_text'):
            try:
                self.pet.speak_text(msg)
            except Exception:
                pass

    # ------------------------------------------------------------ 1 整理
    def _tab_organize(self, w):
        l = QVBoxLayout(w)
        bar = QHBoxLayout()
        self.org_dir = QLineEdit(os.path.join(os.path.expanduser('~'), 'Downloads'))
        bar.addWidget(QLabel('下载目录：'))
        bar.addWidget(self.org_dir, 1)
        bar.addWidget(_btn('选择…', self._pick_org_dir))
        bar.addWidget(_btn('① 扫描并预览', self._org_scan))
        l.addLayout(bar)
        self.org_steps = QLabel('多步计划：扫描 → 分类 → 预览 → 确认 → 执行 → 撤销点')
        self.org_steps.setWordWrap(True)
        l.addWidget(self.org_steps)
        self.org_table = _table(['文件', '归类', '将移动到', '大小'], (260, 90, 330))
        l.addWidget(self.org_table, 1)
        bar2 = QHBoxLayout()
        bar2.addWidget(_btn('② 确认整理（可逆）', self._org_apply, '移动文件，不删除'))
        bar2.addWidget(_btn('↩ 撤销上次整理', lambda: self._undo('organize')))
        bar2.addWidget(_btn('↩ 撤销上次清理', lambda: self._undo('cleanup')))
        bar2.addStretch(1)
        l.addLayout(bar2)

    def _pick_org_dir(self):
        d = QFileDialog.getExistingDirectory(self, '选下载目录', self.org_dir.text())
        if d:
            self.org_dir.setText(d)

    def _org_scan(self):
        self._say('正在扫描下载目录…')
        _bg(self.sig, lambda: ('plan', dp.organize_plan(self.org_dir.text())))

    def _org_apply(self):
        if not self.plan or not self.plan.get('moves'):
            self._say('先点「扫描并预览」')
            return
        n = len(self.plan['moves'])
        if QMessageBox.question(self, '确认', '将移动 %d 个文件到 Doro整理 子目录，可随时撤销。继续？' % n,
                                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        _bg(self.sig, lambda: ('org_apply', dp.organize_apply(self.plan)))

    def _undo(self, kind):
        ok, res = dp.undo_last(kind)
        self._say(('已还原 %d 个文件' % res['count']) if ok else res)
        if ok:
            self.plan = None

    # ------------------------------------------------------------ 2 清理
    def _tab_cleanup(self, w):
        l = QVBoxLayout(w)
        bar = QHBoxLayout()
        bar.addWidget(_btn('按「用没用过」重新分档', self._clean_scan,
                           '加入最近打开、被占用、项目引用等行为信号'))
        bar.addWidget(_btn('清理选中的（可撤销）', self._clean_selected))
        bar.addWidget(_btn('↩ 还原上次清理', lambda: self._undo('cleanup')))
        bar.addStretch(1)
        l.addLayout(bar)
        self.clean_combo = QComboBox()
        self.clean_combo.addItems(['基本可以删', '建议留着', '删之前想一想'])
        self.clean_combo.currentIndexChanged.connect(self._fill_clean)
        l.addWidget(self.clean_combo)
        self.clean_table = _table(['文件', '档位', '理由', '大小'], (300, 90, 300))
        l.addWidget(self.clean_table, 1)
        self.clean_hist = QPlainTextEdit()
        self.clean_hist.setReadOnly(True)
        self.clean_hist.setMaximumHeight(90)
        l.addWidget(self.clean_hist)

    def _clean_scan(self):
        self._say('扫描中，行为信号需要逐个文件确认，稍等…')
        def work():
            return ('clean', dp.advise_cleanup(fa.scan_cleanup()))
        _bg(self.sig, work)

    def _fill_clean(self):
        if not self.clean_advice:
            return
        idx = self.clean_combo.currentIndex()
        level = ('safe', 'review', 'careful')[idx]
        t = self.clean_table
        t.setRowCount(0)
        for b in self.clean_advice['buckets']:
            if b['level'] != level:
                continue
            for it in b['items'][:400]:
                _row(t, [it['path'], it['advice_text'],
                         '；'.join(it['reasons'][:3]), fa.human_size(it.get('size', 0))])
        self._say('%s：%d 个，共 %s' %
                  (self.clean_combo.currentText(), t.rowCount(),
                   fa.human_size(next(b['total'] for b in self.clean_advice['buckets']
                                      if b['level'] == level))))

    def _clean_selected(self):
        sel = self.clean_table.selectionModel().selectedRows()
        if not sel:
            self._say('先在表里选中要清理的文件')
            return
        paths = [self.clean_table.item(r.row(), 0).text() for r in sel]
        if QMessageBox.question(self, '确认', '把 %d 个文件移到 Doro 暂存区（不是彻底删除，可一键还原）。继续？' %
                                len(paths), QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        _bg(self.sig, lambda: ('cleanup', dp.cleanup_move(paths)))

    # ------------------------------------------------------------ 3 批量体检
    def _tab_inspect(self, w):
        l = QVBoxLayout(w)
        bar = QHBoxLayout()
        bar.addWidget(_btn('选多个文件…', self._pick_files))
        bar.addWidget(_btn('选整个文件夹…', self._pick_folder))
        bar.addStretch(1)
        l.addLayout(bar)
        self.ins_head = QLabel('拖多个文件过来时先看汇总，再点进去看单个。')
        l.addWidget(self.ins_head)
        self.ins_table = _table(['文件', '结论', '高危项', '大小'], (330, 160, 90))
        self.ins_table.itemClicked.connect(self._ins_show)
        l.addWidget(self.ins_table, 1)
        self.ins_detail = QPlainTextEdit()
        self.ins_detail.setReadOnly(True)
        self.ins_detail.setMaximumHeight(120)
        l.addWidget(self.ins_detail)
        bar2 = QHBoxLayout()
        self.ins_q = QComboBox()
        self.ins_q.addItems(['它是干什么的', '我该删吗', '来源可信吗'])
        bar2.addWidget(self.ins_q)
        bar2.addWidget(_btn('追问 Doro', self._ins_ask))
        l.addLayout(bar2)

    def _pick_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, '选多个文件')
        if files:
            self._run_inspect(files)

    def _pick_folder(self):
        d = QFileDialog.getExistingDirectory(self, '选文件夹')
        if d:
            files = []
            for root, _, names in os.walk(d):
                for n in names[:200]:
                    files.append(os.path.join(root, n))
                if len(files) >= 120:
                    break
            self._run_inspect(files)

    def _run_inspect(self, files):
        self._say('正在体检 %d 个文件…' % len(files))
        def work():
            return ('inspect', [fa.inspect_file(p, deep=False) for p in files])
        _bg(self.sig, work)

    def _ins_show(self, item):
        r = item.row()
        if r >= len(self.infos):
            return
        info = self.infos[r]
        words, src = dp.plain_words(info, getattr(self.pet, 'llm_ask', None))
        self.ins_detail.setPlainText(words + '\n\n（%s；本地规则共 %d 条发现）' %
                                     ('模型润色' if src == 'llm' else '本地模板',
                                      len(info.get('findings') or [])))
        self._cur_info = info

    def _ins_ask(self):
        info = getattr(self, '_cur_info', None)
        if not info:
            self._say('先点表里某一行')
            return
        self.ins_detail.appendPlainText('\nQ：' + self.ins_q.currentText() +
                                        '\nA：' + dp.answer_about(info, self.ins_q.currentText(),
                                                                 getattr(self.pet, 'llm_ask', None)))

    # ------------------------------------------------------------ 4 统计
    def _tab_stats(self, w):
        l = QVBoxLayout(w)
        bar = QHBoxLayout()
        bar.addWidget(_btn('刷新', self._stats_refresh))
        bar.addStretch(1)
        l.addLayout(bar)
        self.stats_text = QPlainTextEdit()
        self.stats_text.setReadOnly(True)
        l.addWidget(self.stats_text, 1)
        self.site_table = _table(['站点 / 对象', '告警次数'], (400,))
        l.addWidget(self.site_table, 1)
        self._stats_refresh()

    def _stats_refresh(self):
        s = dp.stats_snapshot()
        wk = s['weekly']
        lines = [
            '📊 Doro 本地数据看板',
            '────────────────────────',
            '累计拦截告警：%d 次（合并同类后 %d 条）' % (s['blocked'], s['folded']),
            '累计清理：%d 个文件 / %s' % (s['cleaned_files'], s['cleaned_bytes_human']),
            '清理批次：%d 次，仍有 %d 个可撤销点' % (s['cleanups'], s['undo_points']),
            '保险箱文件：%d 个；长期记忆：%d 条；定时任务：%d 个' %
            (s['vault_files'], s['memories'], s['schedules']),
            '',
            '最近 7 天：%s' % wk['headline'],
            '每日分布：' + '，'.join('%s %d 次' % (d['day'], d['count'])
                                  for d in wk['by_day']) if wk['by_day'] else '每日分布：暂无',
            '风险等级：' + '，'.join('%s %d' % (k, v) for k, v in wk['levels'].items()),
        ]
        self.stats_text.setPlainText('\n'.join(lines))
        t = self.site_table
        t.setRowCount(0)
        for s_ in wk['sites']:
            _row(t, [s_['name'], s_['count']])

    # ------------------------------------------------------------ 5 记忆 / 保险箱
    def _tab_memory(self, w):
        l = QVBoxLayout(w)
        bar = QHBoxLayout()
        self.mem_key = QLineEdit()
        self.mem_key.setPlaceholderText('比如：报销单在哪')
        self.mem_val = QLineEdit()
        self.mem_val.setPlaceholderText('比如：在下载目录')
        self.mem_kind = QComboBox()
        self.mem_kind.addItems(['fact（事实）', 'preference（偏好）'])
        bar.addWidget(self.mem_key, 1)
        bar.addWidget(self.mem_val, 1)
        bar.addWidget(self.mem_kind)
        bar.addWidget(_btn('记住', self._mem_add))
        l.addLayout(bar)
        self.mem_table = _table(['记住的事', '内容', '类型', '时间'], (200, 280, 110))
        l.addWidget(self.mem_table, 1)
        bar2 = QHBoxLayout()
        bar2.addWidget(_btn('忘掉选中', self._mem_del))
        bar2.addWidget(_btn('备份选中的重要文件进保险箱', self._vault_add))
        bar2.addWidget(_btn('从保险箱还原选中', self._vault_restore))
        bar2.addStretch(1)
        l.addLayout(bar2)
        self.vault_table = _table(['保险箱文件', '原路径', '大小', '备份时间'], (180, 300, 90))
        l.addWidget(self.vault_table, 1)
        self._mem_refresh()

    def _mem_refresh(self):
        t = self.mem_table
        t.setRowCount(0)
        for r in dp.recall():
            _row(t, [r['key'], r['value'], r.get('kind', ''), r.get('time', '')])
        v = self.vault_table
        v.setRowCount(0)
        self._vault_rows = dp.vault_list()
        for r in self._vault_rows:
            _row(v, [r.get('name', ''), r.get('path', ''),
                     fa.human_size(r.get('size', 0)), r.get('time', '')])

    def _mem_add(self):
        kind = 'preference' if self.mem_kind.currentIndex() == 1 else 'fact'
        ok, res = dp.remember(self.mem_key.text(), self.mem_val.text(), kind)
        self._say(('记住了：' + res['key']) if ok else res)
        if ok:
            self.mem_key.clear()
            self.mem_val.clear()
            self._mem_refresh()

    def _mem_del(self):
        sel = self.mem_table.selectionModel().selectedRows()
        for r in sel:
            dp.forget(self.mem_table.item(r.row(), 0).text())
        self._mem_refresh()
        self._say('已忘掉 %d 条' % len(sel))

    def _vault_add(self):
        files, _ = QFileDialog.getOpenFileNames(self, '选要加密备份的小文件（≤5MB）')
        okc, fail = 0, []
        for p in files:
            ok, res = dp.vault_add(p)
            okc += 1 if ok else 0
            if not ok:
                fail.append('%s：%s' % (os.path.basename(p), res))
        self._mem_refresh()
        self._say('备份成功 %d 个%s' % (okc, ('；失败 ' + '，'.join(fail)) if fail else ''))

    def _vault_restore(self):
        sel = self.vault_table.selectionModel().selectedRows()
        if not sel:
            self._say('先在保险箱表里选中一行')
            return
        r = sel[0].row()
        vid = self._vault_rows[r]['id']
        ok, out = dp.vault_restore(vid)
        self._say(('已还原到 ' + out) if ok else out)

    # ------------------------------------------------------------ 6 定时 / 启动项
    def _tab_sched(self, w):
        l = QVBoxLayout(w)
        bar = QHBoxLayout()
        self.sch_kind = QComboBox()
        self.sch_kind.addItems(['每天安全汇报', '每周清理建议', '自定义'])
        self.sch_hour = QComboBox()
        self.sch_hour.addItems(['%02d' % h for h in range(24)])
        self.sch_hour.setCurrentIndex(9)
        self.sch_days = QComboBox()
        self.sch_days.addItems(['每天', '每周一', '每周三', '每周五', '周一/三/五'])
        bar.addWidget(self.sch_kind)
        bar.addWidget(QLabel('点'))
        bar.addWidget(self.sch_hour)
        bar.addWidget(self.sch_days)
        bar.addWidget(_btn('添加', self._sch_add))
        l.addLayout(bar)
        self.sch_table = _table(['任务', '时间', '周期', '状态', 'id'], (180, 80, 120, 80))
        l.addWidget(self.sch_table, 1)
        bar2 = QHBoxLayout()
        bar2.addWidget(_btn('删除选中', self._sch_del))
        bar2.addWidget(_btn('启动项 / 计划任务体检', self._startup_audit))
        bar2.addWidget(_btn('立即检查剪贴板', self._clip_check))
        bar2.addStretch(1)
        l.addLayout(bar2)
        self.sched_out = QPlainTextEdit()
        self.sched_out.setReadOnly(True)
        self.sched_out.setMaximumHeight(180)
        l.addWidget(self.sched_out)
        self._sch_refresh()

    def _sch_refresh(self):
        t = self.sch_table
        t.setRowCount(0)
        names = {'daily_security': '每天安全汇报', 'weekly_cleanup': '每周清理建议', 'custom': '自定义'}
        for r in dp.schedule_list():
            _row(t, [names.get(r['kind'], r['kind']), '%02d:%02d' % (r['hour'], r['minute']),
                     r['days'], '启用' if r['enabled'] else '停用', r['id']])

    def _sch_add(self):
        kind = ('daily_security', 'weekly_cleanup', 'custom')[self.sch_kind.currentIndex()]
        days = ['daily', 'weekly:1', 'weekly:3', 'weekly:5', 'weekly:1,3,5'][self.sch_days.currentIndex()]
        kind = 'weekly_cleanup' if kind == 'weekly_cleanup' else kind
        if kind == 'weekly_cleanup' and days == 'daily':
            days = 'weekly:1'
        dp.schedule_add(kind, int(self.sch_hour.currentText()), 0, days)
        self._sch_refresh()
        self._say('定时任务已添加')

    def _sch_del(self):
        for r in self.sch_table.selectionModel().selectedRows():
            dp.schedule_remove(self.sch_table.item(r.row(), 4).text())
        self._sch_refresh()

    def _startup_audit(self):
        self._say('体检中，需要读系统启动项与计划任务…')
        _bg(self.sig, lambda: ('startup', dp.startup_audit()))

    def _clip_check(self):
        from PyQt5.QtWidgets import QApplication
        txt = QApplication.clipboard().text()
        r = dp.clipboard_check(txt)
        self.sched_out.setPlainText(r['warning'] or '✅ 剪贴板内容没发现危险命令特征。')
        self._say(r['warning'] or '剪贴板安全')

    # ------------------------------------------------------------ 14 截图问 Doro
    def _tab_shot(self, w):
        l = QVBoxLayout(w)
        bar = QHBoxLayout()
        bar.addWidget(_btn('📷 截屏', self._shot_grab))
        self.shot_q = QLineEdit('这页是不是钓鱼页面？帮我解释一下')
        bar.addWidget(self.shot_q, 1)
        bar.addWidget(_btn('问 Doro', self._shot_ask))
        l.addLayout(bar)
        self.shot_preview = QLabel('还没截图。点「截屏」把当前屏幕交给 Doro。')
        self.shot_preview.setAlignment(Qt.AlignCenter)
        self.shot_preview.setMinimumHeight(260)
        l.addWidget(self.shot_preview, 1)
        self.shot_out = QPlainTextEdit()
        self.shot_out.setReadOnly(True)
        self.shot_out.setMaximumHeight(140)
        l.addWidget(self.shot_out)
        self.shot_path = None

    def _shot_grab(self):
        ok, out = dp.screenshot_grab()
        if not ok:
            self._say('截屏失败：' + out)
            return
        self.shot_path = out
        pm = QPixmap(out)
        self.shot_preview.setPixmap(pm.scaled(self.shot_preview.width(), 260,
                                              Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self._say('已截屏：' + out)

    def _shot_ask(self):
        if not self.shot_path or not os.path.isfile(self.shot_path):
            self._say('先点「截屏」')
            return
        self._say('正在看图…')
        llm = getattr(self.pet, 'vision_ask', None)
        _bg(self.sig, lambda: ('shot_answer',
                               dp.screenshot_answer(self.shot_path,
                                                    self.shot_q.text(), llm)))

    # ------------------------------------------------------------ 8 竞品增强
    def _tab_rivals(self, w):
        l = QVBoxLayout(w)
        bar = QHBoxLayout()
        for text, tag, fn in (
            ('🔄 代理状态', 'rivals_agent', lambda: rv.agent_watch()),
            ('🧽 脱敏测试', 'rivals_scrub', lambda: rv.secret_scrub(self.riv_in.text())),
            ('⛔ 命令护栏', 'rivals_guard', lambda: rv.command_guard(self.riv_in.text())),
            ('🌐 网络体检', 'rivals_net', lambda: rv.ip_leak_guard()),
            ('🙈 隐私守护', 'rivals_privacy', lambda: rv.privacy_guard()),
            ('📖 夜间复盘', 'rivals_recap', lambda: rv.daily_recap()),
            ('🍚 喂一口', 'rivals_feed', lambda: rv.care_feed()),
            ('😴 休息', 'rivals_rest', lambda: rv.care_rest()),
            ('📋 状态 JSON', 'rivals_status', lambda: rv.status_json()),
        ):
            bar.addWidget(_btn(text, lambda t=tag, f=fn: _bg(
                self.sig, lambda: (t, f()))))
        l.addLayout(bar)
        self.riv_in = QLineEdit()
        self.riv_in.setPlaceholderText('在这里粘贴文本或命令，点「脱敏测试」/「命令护栏」')
        l.addWidget(self.riv_in)
        self.riv_table = _table(['项目', '状态', '说明'], (220, 150))
        self.riv_table.setMaximumHeight(190)
        l.addWidget(self.riv_table)
        self.riv_out = QPlainTextEdit()
        self.riv_out.setReadOnly(True)
        l.addWidget(self.riv_out)

    def _rivals_fill(self, rows):
        t = self.riv_table
        t.setRowCount(0)
        for r in rows[:40]:
            _row(t, r)

    # ------------------------------------------------------------ 回传
    def _on_done(self, payload):
        tag, data = payload
        if tag == 'plan':
            self.plan = data
            try:
                m = dp.multi_step_plan(data['root'])
                self.org_steps.setText(m['headline'] + '\n' +
                                       '  →  '.join(s['title'] for s in m['steps']))
            except Exception:
                pass
            t = self.org_table
            t.setRowCount(0)
            for m in data['moves'][:400]:
                _row(t, [os.path.basename(m['src']), m['category'],
                         os.path.dirname(m['dst']), fa.human_size(m['size'])])
            self._say(data['error'] or '预览：%d 个文件将按 %d 类分堆，共 %s（尚未移动任何文件）' %
                      (len(data['moves']), len(data['groups']), fa.human_size(data['total'])))
        elif tag == 'org_apply':
            self._say('已整理 %d 个文件，可随时点「撤销上次整理」' % data['moved'])
            self.plan = None
        elif tag == 'clean':
            self.clean_advice = data
            self._fill_clean()
            hist = dp.cleanup_history()
            self.clean_hist.setPlainText('最近清理：' + ('；'.join(
                '%s 清了 %d 个 / %s' % (h['time'], h['count'], fa.human_size(h['bytes']))
                for h in hist[-8:]) or '暂无'))
        elif tag == 'cleanup':
            self._say('已移入 Doro 暂存区 %d 个 / %s，可一键还原' %
                      (data['ok'], fa.human_size(data['bytes'])))
        elif tag == 'inspect':
            self.infos = data
            s = dp.batch_summary(data)
            self.ins_head.setText(s['headline'] + '（点某一行看大白话结论）')
            t = self.ins_table
            t.setRowCount(0)
            for r in s['rows']:
                _row(t, [r['name'], r['verdict_text'], r['high'], r['size_human']])
            self._say(s['headline'])
        elif tag == 'startup':
            a = data
            lines = [a['summary']]
            if a['error']:
                lines.append('（部分读取失败：%s）' % a['error'][:200])
            for x in a['suspect'][:20]:
                lines.append('⚠ %s %s：%s' % (x['type'], x['name'], x['why']))
            lines.append('自启项示例：')
            lines += ['  - %s：%s' % (r['name'], (r['command'] or '')[:120])
                      for r in a['startup'][:15]]
            lines.append('启用的计划任务示例：')
            lines += ['  - %s %s' % (r['path'], r['name']) for r in a['tasks'][:15]]
            self.sched_out.setPlainText('\n'.join(lines))
            self._say(a['summary'])
        elif tag == 'shot_answer':
            text, src = data
            self.shot_out.setPlainText(text)
            self._say('看图回答（%s）' % ('视觉模型' if src == 'llm' else '本地兜底'))
        elif tag == 'rivals_agent':
            self._rivals_fill([['总览', data['state_text'], data['summary']]] +
                              [[a['name'], a['state_text'],
                                '%d 个会话，%s' % (a['files'], a['last_ago'])]
                               for a in data['agents']])
            self.riv_out.setPlainText(data['summary'] + '\n' + '\n'.join(data['alerts']))
            self._say(data['summary'])
        elif tag == 'rivals_scrub':
            self.riv_out.setPlainText('脱敏 %d 处：%s\n\n%s' % (
                data['hits'], '、'.join('%s×%d' % x for x in data['counts'].items()) or '无',
                data['text']))
            self._say('脱敏 %d 处，原文未落盘' % data['hits'])
        elif tag == 'rivals_guard':
            self.riv_out.setPlainText((data['warning'] or '没发现危险命令') + '\n' +
                                     '\n'.join('· %s %s' % (m['level'], m['why'])
                                               for m in data['matches']))
            self._say(data['warning'] or '没发现危险命令')
        elif tag == 'rivals_net':
            rows = [['系统代理', '开' if data['proxy']['enabled'] else '关',
                     data['proxy']['server'] or data['proxy']['error']]]
            rows += [['网卡 / ' + a['name'], '虚拟' if a in data['vpn_adapters'] else '普通',
                      '、'.join(a['ips']) or '无 IPv4'] for a in data['adapters']]
            self._rivals_fill(rows)
            self.riv_out.setPlainText(data['summary'] + '\n' +
                                     '\n'.join('· ' + r for r in data['risks']))
            self._say(data['summary'])
        elif tag == 'rivals_privacy':
            self.riv_out.setPlainText(data['summary'] + '\n' +
                                     '\n'.join('· ' + r for r in data['reasons']) +
                                     '\n（只判窗口样式/进程名，不读输入内容、不截图）')
            self._say(data['summary'])
        elif tag == 'rivals_recap':
            self.riv_out.setPlainText(data['text'])
            self._say('最近 24 小时采样 %d 次' % data['samples'])
        elif tag in ('rivals_feed', 'rivals_rest'):
            s = data
            self.riv_out.setPlainText('%s｜饱腹 %d 心情 %d 精力 %d｜已喂 %d 次｜皮肤 %s' %
                                     (s['status_text'], s['hunger'], s['mood'],
                                      s['energy'], s['fed'], s['skin']))
            self._say(s['status_text'])
        elif tag == 'rivals_status':
            self.riv_out.setPlainText(json.dumps(data, ensure_ascii=False, indent=2))
            self._say('状态快照（可直接给 CLI / MCP 用）')
        elif tag == 'stats':
            self._stats_refresh()
