# -*- coding: utf-8 -*-
"""文件管家纯逻辑单测：类型识别 / 查毒规则 / 找文件 / 清理候选 / 标注 / 备忘录 / 对话指令。

不 import PyQt5，不碰用户真实配置（DOROPET_CONFIG_DIR 隔离），不删任何真实文件。
"""
import os
import sys
import tempfile
import time
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SRC = os.path.join(ROOT, 'work', 'doro_pet')
WORK = tempfile.mkdtemp(prefix='doropet_filelogic_')
os.environ['DOROPET_CONFIG_DIR'] = os.path.join(WORK, 'cfg')
sys.path.insert(0, SRC)

import file_assistant as fa      # noqa: E402

PASS, FAIL = [], []


def check(name, cond, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  OK  ' if cond else '  FAIL ') + name +
          (('  -> ' + str(extra)) if extra else ''))


def write(name, data, root=None):
    p = os.path.join(root or WORK, name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    mode = 'wb' if isinstance(data, bytes) else 'w'
    with open(p, mode, **({} if isinstance(data, bytes) else {'encoding': 'utf-8'})) as fp:
        fp.write(data)
    return p


print('=== 1. 类型识别（不信扩展名） ===')
p = write('a.txt', 'hello world\n第二行\nhttps://example.com/a\n')
check('纯文本识别为 text', fa.detect_type(p)[0] == 'text', fa.detect_type(p))
p = write('b.png', b'\x89PNG\r\n\x1a\n' + b'\x00' * 40)
check('PNG 识别为 image', fa.detect_type(p)[0] == 'image')
p = write('c.jpg', b'MZ' + b'\x00' * 200)
check('jpg 里装的是 PE', fa.detect_type(p)[0] == 'pe')
p = write('d.zip', b'PK\x03\x04' + b'\x00' * 20)
check('ZIP 识别为 zip', fa.detect_type(p)[0] == 'zip')
check('空文件识别为 empty', fa.detect_type(write('e.txt', b''))[0] == 'empty')

print('=== 2. 查毒规则 ===')
info = fa.inspect_file(write('fake.jpg', b'MZ' + b'\x00' * 400), deep=False)
titles = [f['title'] for f in info['findings']]
check('伪装扩展名判高风险', info['verdict'] == 'danger' and
      '扩展名与真实类型不符' in titles, titles)
info = fa.inspect_file(write('发票.pdf.exe', b'MZ' + b'\x00' * 400), deep=False)
check('双扩展名被判出来', '双扩展名伪装' in [f['title'] for f in info['findings']])
eicar = (b'X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*')
info = fa.inspect_file(write('eicar.com', eicar), deep=False)
check('EICAR 被识别', any('EICAR' in f['title'] for f in info['findings']))
p = write('s.ps1', 'powershell -enc SQBFAFgA\nInvoke-Expression $x\n')
info = fa.inspect_file(p, deep=False)
check('可疑脚本判高风险', info['verdict'] == 'danger',
      [(f['title'], f['level']) for f in info['findings']])
zp = os.path.join(WORK, 'pack.zip')
with zipfile.ZipFile(zp, 'w') as z:
    z.writestr('readme.txt', 'hi')
    z.writestr('setup.exe', b'MZ')
    z.writestr('../evil.txt', 'x')
info = fa.inspect_file(zp, deep=False)
titles = [f['title'] for f in info['findings']]
check('压缩包内可执行文件被点名', '压缩包里有可执行文件' in titles, titles)
check('压缩包路径穿越判高风险', '压缩包试图写到上级目录' in titles and
      info['verdict'] == 'danger')
info = fa.inspect_file(write('ok.txt', 'just text\n'), deep=False)
check('普通文本判 clean', info['verdict'] == 'clean', info['findings'])
check('解释里带预览', any('开头内容' in x for x in info['explain']), info['explain'])
check('算出了 sha256', len(info['sha256']) == 64)

print('=== 3. PE 解析 ===')
pe = fa.parse_pe(sys.executable)
check('能解析真实 exe', pe is not None and pe['dlls'], None if pe is None else pe['dlls'][:3])
if pe:
    check('节区非空', len(pe['sections']) > 0, pe['sections'][:4])

print('=== 3b. Defender 结果翻译（不能把「失败」当成「报毒」） ===')
v = fa._defender_verdict(2, 'CmdTool: Failed with hr = 0x80004005. Check MpCmdRun.log')
check('服务没开时判为失败而不是报毒', v['verdict'] == 'error' and not v['ok'], v)
v = fa._defender_verdict(0, 'Scan finished. No threats found.')
check('无威胁判 clean', v['verdict'] == 'clean', v)
v = fa._defender_verdict(2, 'Threat detected: Trojan:Win32/Test')
check('有威胁判 threat', v['verdict'] == 'threat' and 'Trojan' in v['detail'], v)

print('=== 4. 找文件 ===')
root = os.path.join(WORK, 'root')
os.makedirs(os.path.join(root, 'sub'), exist_ok=True)
write('report.pdf', b'%PDF-1.7\n' + b'0' * 100, os.path.join(root, 'sub'))
write('note.txt', 'x' * 10, root)
write('big.bin', b'0' * (3 << 20), root)
res = fa.search('report', roots=[root])
check('关键字命中', len(res) == 1 and res[0]['name'] == 'report.pdf', res)
res = fa.search('', roots=[root], exts=['txt'])
check('扩展名过滤', [r['name'] for r in res] == ['note.txt'], res)
res = fa.search('', roots=[root], min_size=1 << 20)
check('大小过滤', [r['name'] for r in res] == ['big.bin'], res)

print('=== 5. 清理候选 ===')
old = write('old.tmp', b'0' * 2048, root)
os.utime(old, (time.time() - 40 * 86400, time.time() - 40 * 86400))
scan = fa.scan_cleanup(roots=[root])
cats = {c['id']: c for c in scan['categories']}
check('五个分类都在', set(cats) == {'temp', 'installers', 'big_old', 'duplicates',
                                    'recycle_bin'}, list(cats))
check('扫描不会删文件', os.path.exists(old))
check('临时目录分类存在', 'temp' in cats and cats['temp']['level'] == 'safe')
ok, why = fa.is_deletable(os.path.join(os.environ.get('SystemRoot', r'C:\Windows'),
                                       'notepad.exe'))
check('系统目录拒绝删除', not ok and '系统' in why, why)
mine = write('x.json', '{}', os.environ['DOROPET_CONFIG_DIR'])
ok, why = fa.is_deletable(mine)
check('Doro 自己的数据拒绝删除', not ok, why)
ok, why = fa.is_deletable(os.path.join(root, 'note.txt'))
check('用户文件允许进回收站', ok, why)
res = fa.recycle([os.path.join(root, 'nope.txt')])
check('不存在的文件不报错', res and res[0][1] is False)

print('=== 6. 文件标注 ===')
f1 = write('tagme.txt', 'x', root)
fa.set_tags(f1, ['重要', '工作'], note='季度汇报')
t = fa.get_tag(f1)
check('标签与备注写入', t['tags'] == ['重要', '工作'] and t['note'] == '季度汇报', t)
fa.add_tag(f1, '待清理')
check('追加标签', '待清理' in fa.get_tag(f1)['tags'])
fa.remove_tag(f1, '工作')
check('移除标签', '工作' not in fa.get_tag(f1)['tags'])
check('按标签列出', [x['name'] for x in fa.list_tagged('重要')] == ['tagme.txt'])
fa.set_note(f1, '改过的备注')
check('只改备注不丢标签', fa.get_tag(f1)['tags'] == ['重要', '待清理'] and
      fa.get_tag(f1)['note'] == '改过的备注')
os.remove(f1)
check('清理失效标注', fa.prune_tags() == 1 and fa.list_tagged() == [])
info = fa.inspect_file(write('withtag.txt', 'x', root), deep=False)
check('体检结果带出标注', info['tags'] == [] and info['note'] == '')

print('=== 7. 备忘录 ===')
m = fa.add_memo('买牛奶')
check('新增备忘', m and m['text'] == '买牛奶' and not m['done'])
m2 = fa.add_memo('开会', remind_at=time.time() - 5)
check('到点提醒', [x['text'] for x in fa.due_memos()] == ['开会'])
fa.update_memo(m2['id'], reminded=True)
check('提醒后不再重复', fa.due_memos() == [])
fa.update_memo(m['id'], pinned=True)
check('置顶排最前', fa.sorted_memos()[0]['text'] == '买牛奶', fa.sorted_memos())
check('删除备忘', fa.delete_memo(m['id']) and len(fa.load_memos()) == 1)
check('空备忘不写入', fa.add_memo('   ') is None)

print('=== 8. 对话指令 ===')
c = fa.parse_command('记一下：周五交报告')
check('记备忘', c and c['op'] == 'memo_add' and c['text'] == '周五交报告', c)
c = fa.parse_command('提醒我 30分钟后 喝水')
check('带提醒时间', c and c['op'] == 'memo_add' and c['remind_at'], c)
c = fa.parse_command('帮我找一下 最近7天 的 pdf 文件')
check('找文件解析出关键字/扩展名/天数',
      c and c['op'] == 'find' and c['exts'] == ['pdf'] and c['days'] == 7
      and c['keyword'] == '', c)
c = fa.parse_command('找一下 大于100MB 的文件')
check('找文件解析出大小', c and c['op'] == 'find' and c['min_size'] == 100 << 20
      and c['keyword'] == '', c)
c = fa.parse_command('找一下 报销单')
check('纯关键字', c and c['op'] == 'find' and c['keyword'] == '报销单', c)
check('清理指令只开面板', fa.parse_command('帮我清理一下')['op'] == 'clean')
check('备忘列表', fa.parse_command('看看我的备忘录')['op'] == 'memo_list')
check('标注列表', fa.parse_command('查看标注')['op'] == 'tag_list')
check('闲聊不误判', fa.parse_command('今天天气怎么样') is None)
check('设置指令不抢', fa.parse_command('把聊天框改小一点') is None)

print('\n=== 汇总 ===')
print('PASS %d / FAIL %d' % (len(PASS), len(FAIL)))
print('文件管家逻辑测试' + ('全部通过' if not FAIL else '有失败项'))
sys.exit(1 if FAIL else 0)

