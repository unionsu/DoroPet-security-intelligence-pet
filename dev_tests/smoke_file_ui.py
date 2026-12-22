# -*- coding: utf-8 -*-
"""离屏 Qt 冒烟：文件管家（体检卡 / 管家面板 / 对话指令 / 备忘提醒 / 拖放分流）。

不碰用户真实配置（DOROPET_CONFIG_DIR 隔离），不扫真实用户目录（user_roots 打桩到临时目录），
不删任何真实文件。
"""
import os
import sys
import tempfile
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SRC = os.path.join(ROOT, 'work', 'doro_pet')
WORK = tempfile.mkdtemp(prefix='doropet_fileui_')
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ.setdefault('DOROPET_CONFIG_DIR', os.path.join(WORK, 'cfg'))
sys.path.insert(0, SRC)

from PyQt5.QtWidgets import QApplication                      # noqa: E402
from PyQt5.QtCore import QMimeData, QUrl, QPoint, Qt          # noqa: E402
from PyQt5.QtGui import QDropEvent                            # noqa: E402

app = QApplication(sys.argv)

import config_manager as cm       # noqa: E402
import file_assistant as fa       # noqa: E402
import doro_pet as dp             # noqa: E402

PASS, FAIL = [], []


def check(name, cond, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  OK  ' if cond else '  FAIL ') + name +
          (('  -> ' + str(extra)) if extra else ''))


def wait_for(fn, timeout=25.0):
    """等后台线程把结果送回主线程（不开事件循环，processEvents 轮询）。"""
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if fn():
            return True
        time.sleep(0.05)
    return False


# ---- 隔离：扫描目录打桩到临时目录，清理扫描直接给假数据 ----
sample_root = os.path.join(WORK, 'root')
os.makedirs(sample_root, exist_ok=True)
fa.user_roots = lambda: [sample_root]
FAKE_SCAN = {'categories': [
    {'id': 'temp', 'title': '临时文件', 'desc': '测试数据', 'level': 'safe',
     'items': [{'path': os.path.join(sample_root, 'a.tmp'), 'size': 1024,
                'mtime': time.time(), 'reason': '测试', 'action': 'recycle'}],
     'total': 1024, 'count': 1},
    {'id': 'recycle_bin', 'title': '回收站', 'desc': '测试数据', 'level': 'careful',
     'items': [], 'total': 0, 'count': 0, 'action': 'empty_bin'}],
    'total': 1024, 'roots': [sample_root], 'ts': time.time()}
fa.scan_cleanup = lambda roots=None, cancel=None, progress=None: FAKE_SCAN

# ---- 造几个测试文件 ----
fake_exe = os.path.join(sample_root, '发票.pdf.exe')
with open(fake_exe, 'wb') as fp:
    fp.write(b'MZ' + b'\x00' * 600)
note = os.path.join(sample_root, '说明.txt')
with open(note, 'w', encoding='utf-8') as fp:
    fp.write('这是一个说明文件\n里面有个网址 https://example.com/a\n')


def drop(paths=None, text=None):
    md = QMimeData()
    if paths:
        md.setUrls([QUrl.fromLocalFile(p) for p in paths])
    if text:
        md.setText(text)
    ev = QDropEvent(QPoint(10, 10), Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier)
    pet.dropEvent(ev)


print('=== 1. 拖文件给桌宠 → 体检卡 ===')
pet = dp.Pet()
pet.show()
seen = []
pet.analyze_text = lambda raw: seen.append(raw)     # 网址链路打桩记录

drop([fake_exe])
ok = wait_for(lambda: bool(pet.file_card.infos))
check('拖文件后弹出体检卡', pet.file_card.isVisible() and ok,
      pet.file_card.infos[0]['name'] if pet.file_card.infos else None)
info = pet.file_card.infos[0] if pet.file_card.infos else {}
check('认出是伪装成 PDF 的可执行文件', info.get('kind') == 'pe' and
      any(f['title'] == '双扩展名伪装' for f in info.get('findings', [])),
      [f['title'] for f in info.get('findings', [])])
check('结论为高风险', info.get('verdict') == 'danger', info.get('verdict_text'))
check('卡片徽标显示高风险', '高风险' in pet.file_card.badge.text(),
      pet.file_card.badge.text())
check('卡片里解释了它是什么', '可执行' in pet.file_card.view.toPlainText(),
      pet.file_card.view.toPlainText()[:80])
check('拖文件不会误走网址分析', not seen, seen)

print('=== 2. 在卡片上打标签 / 写备注 ===')
pet.file_card.tag_boxes['重要'].setChecked(True)
pet.file_card.note.setText('报销单，别删')
pet.file_card._save_tags()
tag = fa.get_tag(fake_exe)
check('标签与备注落盘', tag['tags'] == ['重要'] and tag['note'] == '报销单，别删', tag)

print('=== 3. 拖文本文件：解释内容 + 给出网址入口 ===')
drop([note])
ok = wait_for(lambda: bool(pet.file_card.infos) and
              pet.file_card.infos[0]['name'] == '说明.txt')
info = pet.file_card.infos[0] if pet.file_card.infos else {}
check('文本文件判为安全', info.get('verdict') == 'clean', info.get('verdict_text'))
check('解释了里面有什么', '开头内容' in ' '.join(info.get('explain') or []),
      info.get('explain'))
check('文本里的网址被提取出来', bool((info.get('text') or {}).get('urls')))
check('出现「分析里面的网址」按钮', pet.file_card.b_url.isVisible())
pet.file_card._analyze_url()
check('点它走原来的站点分析链路', seen and 'example.com' in seen[0], seen)

print('=== 4. 拖网址 → 仍然走站点分析 ===')
drop(text='https://example.org/x')
check('纯网址拖放不被文件功能抢走', seen and seen[-1] == 'https://example.org/x', seen)

print('=== 5. 对话指令：记备忘 / 找文件 / 清理 ===')
pet.bubble.show()
hist0 = len(pet.bubble.history)
pet.bubble.input.setText('记一下：周五交报告')
pet.bubble.send()
memos = fa.load_memos()
check('「记一下」写进备忘录', memos and memos[0]['text'] == '周五交报告', memos[:1])
check('聊天框里有回话', '记好了' in pet.bubble.view.toPlainText())
check('不调用大模型', len(pet.bubble.history) == hist0, pet.bubble.history)

pet.bubble.input.setText('帮我清理一下')
pet.bubble.send()
check('「清理」打开的是管家面板而不是直接删',
      pet.file_hub is not None and pet.file_hub.tabs.currentIndex() == 1,
      pet.file_hub.tabs.currentIndex() if pet.file_hub else None)
ok = wait_for(lambda: bool(getattr(pet.file_hub, '_cleanup', None)))
check('清理页只列清单（扫描结果已到）', ok and
      pet.file_hub._cat_tables.get('temp') is not None,
      list(getattr(pet.file_hub, '_cat_tables', {})))
check('扫描不会删文件', os.path.exists(fake_exe) and os.path.exists(note))

pet.bubble.input.setText('找一下 说明')
pet.bubble.send()
check('「找一下」打开找文件页', pet.file_hub.tabs.currentIndex() == 0)
ok = wait_for(lambda: len(pet.file_hub._results) > 0)
check('找到了文件', ok and any(r['name'] == '说明.txt' for r in pet.file_hub._results),
      [r['name'] for r in pet.file_hub._results])

print('=== 6. 管家面板：标注页 / 备忘录页 ===')
pet.file_hub.open_tab('tags')
rows = pet.file_hub._tagged
check('标注页列出了刚打的标签', any(r['name'] == '发票.pdf.exe' for r in rows), rows)
pet.file_hub.open_tab('memo')
check('备忘录页列出刚记的那条',
      any(m['text'] == '周五交报告' for m in pet.file_hub._memos))

print('=== 7. 到点备忘提醒 ===')
m = fa.add_memo('该喝水了', remind_at=time.time() - 3)
pet.check_memos()
check('到点备忘被标记为已提醒',
      fa.update_memo(m['id'])['reminded'] is True or
      any(x['id'] == m['id'] and x['reminded'] for x in fa.load_memos()))
check('提醒后不再重复', not any(x['id'] == m['id'] for x in fa.due_memos()))

print('=== 8. 聊天框吸附 + 尾巴 ===')
pet.bubble.attached = True
pet.bubble.offset = None
pet.move(300, 520)          # 离屏屏幕只有 800x600，放低一点上面才摆得下
pet.place_bubble()
r = pet.model_rect()
check('聊天框贴在桌宠上方', pet.bubble.y() + pet.bubble.height() <= r.top() + 4,
      (pet.bubble.y(), pet.bubble.height(), r.top()))
check('尾巴朝下', pet.bubble.tail == 'down')

print('\n=== 汇总 ===')
print('PASS %d / FAIL %d' % (len(PASS), len(FAIL)))
print('文件管家界面冒烟测试' + ('全部通过' if not FAIL else '有失败项'))
sys.exit(1 if FAIL else 0)

