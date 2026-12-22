# -*- coding: utf-8 -*-
"""桌面智能体版期末 PPT：导 PDF、逐页文字越界检查、缩略图总览、口径核查。"""
import os
import re
import sys

import fitz
import win32com.client
from pptx import Presentation

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
OUT = os.path.join(ROOT, 'outputs')
PREV = os.path.join(ROOT, 'work', 'preview', 'agent')
os.makedirs(PREV, exist_ok=True)

name = sys.argv[1] if len(sys.argv) > 1 else '信息安全学期末结题汇报-桌面智能体版.pptx'
pptx = os.path.join(OUT, name)
pdf = os.path.join(PREV, 'agent.pdf')

# ---- 1. 文本口径核查（不依赖 Office） ----
prs = Presentation(pptx)
texts = []
for s in prs.slides:
    for sh in s.shapes:
        if sh.has_text_frame:
            texts.append(sh.text_frame.text)
        if sh.has_table:
            for row in sh.table.rows:
                for c in row.cells:
                    texts.append(c.text)
t = '\n'.join(texts)
print('=== 口径核查 ===')
print('  页数:', len(prs.slides))
for k in ['桌面智能体', '研究重心调整', '验证场景', '评测集', '18 组',
          '分级对照实验', '实验', '智能体', 'Doro', '不是 VGG16',
          '开题承诺与兑现', '预实验']:
    print('  %-16s %d' % (k, t.count(k)))
pages = re.findall(r'(\d{2}) / 12', t)
print('  页码:', ' '.join(pages) if pages else '(未检出)')
print('  连续页码 OK:', pages == ['%02d' % i for i in range(1, 13)])
# 不实正面断言（「不是 VGG16」「不自主阻断」这类如实否定不算）
def positive_hit(k):
    for m in re.finditer(re.escape(k), t):
        ctx = t[max(0, m.start() - 14):m.start()]
        if not any(n in ctx for n in ('不是', '不', '别', '未', '无', '勿')):
            return True
    return False


bad_assert = [k for k in ['基于 VGG16', 'VGG16 预训练', '自主阻断', '自动拦截所有',
                          '效果已验证', '阶段 0 ✓', '原型已实现'] if positive_hit(k)]
print('  不实断言命中:', bad_assert or '✔ 无（否定式如实表述已保留）')
print('  期中承诺对照已移除:', '开题承诺与兑现' not in t)

# ---- 2. PowerPoint 导 PDF + 越界检查 ----
app = win32com.client.Dispatch('PowerPoint.Application')
app.Visible = 1
try:
    pres = app.Presentations.Open(pptx, WithWindow=False)
    pres.SaveAs(pdf, 32)   # ppSaveAsPDF
    pres.Close()
    doc = fitz.open(pdf)
    print('\n=== 版式校验 ===')
    print('  PDF 页数:', len(doc))
    bad = []
    thumbs = []
    for i, page in enumerate(doc):
        for b in page.get_text('blocks'):
            x0, y0, x1, y1 = b[:4]
            if x1 > 962 or y1 > 542 or x0 < -2 or y0 < -2:
                bad.append((i + 1, round(x0), round(y0), round(x1), round(y1),
                            b[4][:30].replace('\n', ' ')))
        thumbs.append(page.get_pixmap(matrix=fitz.Matrix(0.75, 0.75), alpha=False))
    if bad:
        print('  越界文字块:')
        for b in bad[:12]:
            print('   !', b)
    else:
        print('  ✔ 无文字越出页面')
    cols = 3
    w, h = thumbs[0].width, thumbs[0].height
    rows = (len(thumbs) + cols - 1) // cols
    sheet = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, w * cols, h * rows))
    sheet.set_rect(sheet.irect, (255, 255, 255))
    for i, pix in enumerate(thumbs):
        r, c = divmod(i, cols)
        pix.set_origin(c * w, r * h)
        sheet.copy(pix, pix.irect)
    grid = os.path.join(PREV, 'agent_grid.png')
    sheet.save(grid)
    print('  总览图:', grid)
    # 关键页大图
    for p in [2, 3, 7, 8]:
        pix = doc[p].get_pixmap(matrix=fitz.Matrix(1.45, 1.45), alpha=False)
        out = os.path.join(PREV, 'agent_p%d.png' % (p + 1))
        pix.save(out)
        print('  大图:', out)
    doc.close()
finally:
    app.Quit()
