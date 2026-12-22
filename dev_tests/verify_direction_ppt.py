# -*- coding: utf-8 -*-
"""方向性意见改稿后的双 PPT 校验：口径 / 泄露词 / 页码 / PDF 越界 / 总览图。"""
import os
import re
import sys

import fitz
import win32com.client
from pptx import Presentation

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
OUT = os.path.join(ROOT, 'outputs')
PREV = os.path.join(ROOT, 'work', 'preview', 'direction')
os.makedirs(PREV, exist_ok=True)

MID = '信息安全学期中开题汇报-重构版.pptx'
FIN = '信息安全学期末结题汇报-桌面智能体版.pptx'

# 期中：研究主体必须是桌面智能体，且不能有实验设计框架 / 期末实现细节
MID_MUST = ['桌面智能体', '系统设计与原型构建', '可降级', '可解释',
            '隐私优先', '评测口径', '开题']
MID_BAN = ['分级对照实证', '用例矩阵', 'M1–M3', '量化防御评分卡',
           '18 组', '实验法（主）', 'Impossible', 'str_replace',
           'Doro', 'Live2D', 'MiniMax', 'VGG', 'DPAPI', '18777',
           '站点学习', '577.9', 'Edge 插件', 'moc3', '暑假']
# 期末：不能再声称「期中未改动 / 保留旧实验开题」
FIN_MUST = ['桌面智能体', '开题承诺', '结题兑现', '验证场景', '评测集']
FIN_BAN = ['期中 PPT 未改动', '期中开题口径（保留）', '研究重心调整',
           '形式上是实验开题']


def all_text(pptx):
    prs = Presentation(pptx)
    out = []
    for s in prs.slides:
        for sh in s.shapes:
            if sh.has_text_frame:
                out.append(sh.text_frame.text)
            if sh.has_table:
                for row in sh.table.rows:
                    for c in row.cells:
                        out.append(c.text)
    return prs, '\n'.join(out)


def check(tag, name, must, ban, total, quiet_words=()):
    pptx = os.path.join(OUT, name)
    prs, t = all_text(pptx)
    print(f'\n=== {tag} 口径核查 ===')
    print('  页数:', len(prs.slides), '| 期望', total, '|',
          'OK' if len(prs.slides) == total else 'FAIL')
    miss = [k for k in must if k not in t]
    hit = [k for k in ban if k in t]
    print('  必备词缺失:', miss or '无')
    print('  违禁词命中:', hit or '无')
    pages = re.findall(r'(\d{2}) / %d' % total, t)
    ok = pages == ['%02d' % i for i in range(1, total + 1)]
    print('  页码连续:', 'OK' if ok else f'FAIL {pages}')
    for w in quiet_words:
        print('  参考计数 %-12s %d' % (w, t.count(w)))
    return pptx, (not miss and not hit and ok and len(prs.slides) == total)


mid_path, mid_ok = check('期中', MID, MID_MUST, MID_BAN, 10,
                         ('实验', '桌面智能体', '拟', '期末', '原型'))
fin_path, fin_ok = check('期末', FIN, FIN_MUST, FIN_BAN, 12,
                         ('桌面智能体', '开题', '实验'))

# ---------------- PDF 渲染 + 越界 ----------------
app = win32com.client.Dispatch('PowerPoint.Application')
app.Visible = 1
try:
    for tag, pptx in [('mid', mid_path), ('fin', fin_path)]:
        pdf = os.path.join(PREV, tag + '.pdf')
        pres = app.Presentations.Open(pptx, WithWindow=False)
        pres.SaveAs(pdf, 32)
        pres.Close()
        doc = fitz.open(pdf)
        bad, thumbs = [], []
        for i, page in enumerate(doc):
            for b in page.get_text('blocks'):
                x0, y0, x1, y1 = b[:4]
                if x1 > 962 or y1 > 542 or x0 < -2 or y0 < -2:
                    bad.append((i + 1, round(x0), round(y0), round(x1), round(y1),
                                b[4][:28].replace('\n', ' ')))
            thumbs.append(page.get_pixmap(matrix=fitz.Matrix(0.75, 0.75), alpha=False))
        print(f'\n=== {tag} 版式校验 ===  PDF {len(doc)} 页')
        if bad:
            print('  越界文字块:')
            for b in bad[:15]:
                print('   !', b)
        else:
            print('  OK 无文字越出页面')
        cols = 3
        w, h = thumbs[0].width, thumbs[0].height
        rows = (len(thumbs) + cols - 1) // cols
        sheet = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, w * cols, h * rows))
        sheet.set_rect(sheet.irect, (255, 255, 255))
        for i, pix in enumerate(thumbs):
            r, c = divmod(i, cols)
            pix.set_origin(c * w, r * h)
            sheet.copy(pix, pix.irect)
        grid = os.path.join(PREV, tag + '_grid.png')
        sheet.save(grid)
        print('  总览图:', grid)
        # 期中关键页大图：封面 / 研究问题 / 文献 / 技术路线 / 创新点
        for p in ([0, 3, 4, 6, 7] if tag == 'mid' else [2]):
            big = doc[p].get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False)
            bp = os.path.join(PREV, f'{tag}_p{p + 1}.png')
            big.save(bp)
            print('  大图:', bp)
        doc.close()
        if bad:
            mid_ok = mid_ok and tag != 'mid'
            fin_ok = fin_ok and tag != 'fin'
finally:
    app.Quit()

print('\n=== 结论 ===')
print('  期中:', 'PASS' if mid_ok else 'FAIL')
print('  期末:', 'PASS' if fin_ok else 'FAIL')
sys.exit(0 if (mid_ok and fin_ok) else 1)
