# -*- coding: utf-8 -*-
"""把两份重构版 PPT 导成 PDF 并渲染缩略图总览，检查版式溢出与文字越界。"""
import os
import sys

import fitz
import win32com.client

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
OUT = os.path.join(ROOT, 'outputs')
PREV = os.path.join(ROOT, 'work', 'preview', 'rewrite')
os.makedirs(PREV, exist_ok=True)

FILES = [
    ('mid', '信息安全学期中开题汇报-重构版.pptx'),
    ('final', '信息安全学期末结题汇报-重构版.pptx'),
]

app = win32com.client.Dispatch('PowerPoint.Application')
app.Visible = 1
try:
    for tag, name in FILES:
        pptx = os.path.join(OUT, name)
        pdf = os.path.join(PREV, tag + '.pdf')
        pres = app.Presentations.Open(pptx, WithWindow=False)
        pres.SaveAs(pdf, 32)  # 32 = ppSaveAsPDF
        pres.Close()
        doc = fitz.open(pdf)
        print(f'[{tag}] {name}: {len(doc)} 页 -> {pdf}')
        # 逐页文字越界检查（页面 960 x 540 pt）
        bad = []
        thumbs = []
        for i, page in enumerate(doc):
            for b in page.get_text('blocks'):
                x0, y0, x1, y1 = b[:4]
                if x1 > 962 or y1 > 542 or x0 < -2 or y0 < -2:
                    bad.append((i + 1, round(x0), round(y0), round(x1), round(y1),
                                b[4][:30].replace('\n', ' ')))
            pix = page.get_pixmap(matrix=fitz.Matrix(0.75, 0.75), alpha=False)
            thumbs.append(pix)
        if bad:
            print('  越界文字块:')
            for b in bad[:12]:
                print('   !', b)
        else:
            print('  ✔ 无文字越出页面')
        # 缩略图网格 3 列
        cols = 3
        w = thumbs[0].width; h = thumbs[0].height
        rows = (len(thumbs) + cols - 1) // cols
        sheet = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, w * cols, h * rows))
        sheet.set_rect(sheet.irect, (255, 255, 255))
        for i, pix in enumerate(thumbs):
            r, c = divmod(i, cols)
            pix.set_origin(c * w, r * h)
            sheet.copy(pix, pix.irect)
        out_png = os.path.join(PREV, tag + '_grid.png')
        sheet.save(out_png)
        print('  总览图:', out_png)
        doc.close()
finally:
    app.Quit()
