# -*- coding: utf-8 -*-
"""回归：① Live2D 模型自带语音解析 ② .lpk 加密音频还原
        ③ 界面缩放 / 可放大窗口 ④ 聊天框与告警卡不占任务栏
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'doro_pet'))
sys.path.insert(0, ROOT)

# 测试隔离：配置只写临时目录，绝不碰用户真实的 %APPDATA%\DoroPet
import os as _os, tempfile as _tf
_os.environ.setdefault('DOROPET_CONFIG_DIR', _tf.mkdtemp(prefix='doropet_cfgtest_'))

RESULTS = []


def check(name, ok, extra=''):
    RESULTS.append((name, bool(ok), extra))
    print(('[PASS] ' if ok else '[FAIL] ') + name + (('  ' + str(extra)) if extra else ''))


def fake_wav():
    return b'RIFF' + (36).to_bytes(4, 'little') + b'WAVEfmt ' + b'\x00' * 28


def fake_mp3():
    return b'ID3\x03\x00\x00\x00\x00\x00\x00' + b'\xff\xfb\x90\x00' + b'\x00' * 64


def make_model(folder):
    os.makedirs(os.path.join(folder, 'sounds'), exist_ok=True)
    os.makedirs(os.path.join(folder, 'motions'), exist_ok=True)
    open(os.path.join(folder, 'sounds', 'hello.wav'), 'wb').write(fake_wav())
    open(os.path.join(folder, 'sounds', 'bye.mp3'), 'wb').write(fake_mp3())
    d = {
        'Version': 3,
        'FileReferences': {
            'Moc': 'm.moc3',
            'Textures': ['m.2048/texture_00.png'],
            'Motions': {
                'Idle': [{'File': 'motions/idle.motion3.json',
                          'Sound': 'sounds/hello.wav', 'Text': '你好呀～'}],
                'TapBody': [{'File': 'motions/tap.motion3.json',
                             'Sound': 'sounds/bye.mp3', 'Text': '别戳我啦'}],
                '': [{'File': 'motions/silent.motion3.json'}],
            },
        },
    }
    with open(os.path.join(folder, 'm.model3.json'), 'w', encoding='utf-8') as fp:
        json.dump(d, fp, ensure_ascii=False)
    open(os.path.join(folder, 'm.moc3'), 'wb').write(b'MOC3' + b'\x00' * 32)


def test_describe():
    import live2d_audio
    tmp = tempfile.mkdtemp(prefix='DoroVoice_')
    try:
        make_model(tmp)
        info = live2d_audio.describe(tmp)
        check('扫描到 2 个音频文件', len(info['sounds']) == 2, info['sounds'])
        check('解析出 2 条动作语音绑定', len(info['bound']) == 2)
        check('两条 Sound 都能定位到真实文件',
              all(b['path'] and os.path.isfile(b['path']) for b in info['bound']))
        check('解析出 2 条台词文本', len(info['captions']) == 2, info['captions'])
        check('格式识别 wav + mp3', set(info['formats']) == {'.wav', '.mp3'}, info['formats'])
        check('按动作组/序号能取到语音',
              os.path.basename(live2d_audio.pick_motion_sound(tmp, 'TapBody', 0)) == 'bye.mp3')
        check('引用缺扩展名仍能定位',
              live2d_audio.resolve_sound(tmp, 'sounds/hello').endswith('hello.wav'))
        check('哈希/带 bin3 后缀引用不误报为空',
              live2d_audio.resolve_sound(tmp, 'nope/' + 'a' * 32 + '.bin3') == '')
        check('静态降级随机取音不重复',
              live2d_audio.pick_any_sound(tmp, info['sounds'][0]) == info['sounds'][1])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def make_lpk(folder):
    """合成 STM_1_0 加密包：一个 model3.json + 一个 wav，文件名都是 md5 哈希"""
    import lpk_import as lp
    os.makedirs(folder, exist_ok=True)
    fid, meta, mid = '2580339597', 'unit-test-meta', 'unit-model'
    wav_name = hashlib.md5(b'voice/hello.wav').hexdigest() + '.bin3'
    moc_name = hashlib.md5(b'model.moc3').hexdigest() + '.bin3'
    model = {
        'Version': 3,
        'FileReferences': {
            'Moc': moc_name,
            'Textures': [],
            'Motions': {
                'TapBody': [{'File': 'motions/tap.motion3.json',
                             'Sound': 'sounds/' + wav_name,
                             'Text': '测试台词'}],
            },
        },
    }
    plain = {
        md5_name('config.mlve'): json.dumps(
            {'type': 'STM_1_0', 'id': mid, 'encrypt': 'true', 'name': 'voice-model'},
            ensure_ascii=False).encode('utf-8'),
        wav_name: fake_wav(),
        moc_name: b'MOC3' + b'\x00' * 32,
        hashlib.md5(b'model3').hexdigest() + '.bin3':
            json.dumps(model, ensure_ascii=False).encode('utf-8'),
    }
    lpk = os.path.join(folder, fid + '.lpk')
    with zipfile.ZipFile(lpk, 'w') as z:
        for name, data in plain.items():
            if name == md5_name('config.mlve'):
                z.writestr(name, data)               # 描述文件必须明文
            else:
                key = lp.genkey(mid + fid + name + meta)
                z.writestr(name, lp.decrypt(key, data))
    with open(os.path.join(folder, 'config.json'), 'w', encoding='utf-8') as fp:
        json.dump({'fileId': fid, 'metaData': meta, 'title': '测试配音模型'}, fp,
                  ensure_ascii=False)
    return lpk


def md5_name(s):
    return hashlib.md5(s.encode()).hexdigest()


def test_lpk_audio():
    import lpk_import as lp
    import live2d_audio
    tmp = tempfile.mkdtemp(prefix='DoroLpkVoice_')
    try:
        lpk = make_lpk(tmp)
        out = os.path.join(tmp, 'unpacked')
        _dir, report = lp.unpack(lpk, out)
        files = report['files']
        wavs = [f for f in files if f.lower().endswith('.wav')]
        check('lpk 解出 wav 音频', len(wavs) == 1, wavs)
        check('报告统计到 1 个配音', report.get('audio') == 1, report.get('sounds'))
        mjs = [f for f in files if f.lower().endswith('.model3.json')]
        check('恢复 model3.json 描述名', len(mjs) == 1, mjs)
        if mjs:
            d = json.load(open(os.path.join(out, mjs[0]), encoding='utf-8'))
            sound = d['FileReferences']['Motions']['TapBody'][0]['Sound']
            check('Sound 哈希引用被改写成真实文件名',
                  sound in files, sound)
            check('Moc 哈希引用也被改写',
                  d['FileReferences']['Moc'] in files, d['FileReferences']['Moc'])
            check('台词 Text 字段保留',
                  d['FileReferences']['Motions']['TapBody'][0]['Text'] == '测试台词')
        info = live2d_audio.describe(out)
        check('解包后的模型能定位到语音文件',
              len(info['bound']) == 1 and bool(info['bound'][0]['path']),
              info['bound'])
        mode, note = lp.classify(out)
        check('带 moc3 的包仍判为可动模型', mode == 'live2d', note)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_motion_callback():
    """模拟 live2d-py 的 onStart 回调，验证「哪个动作 → 哪条配音」"""
    import live2d_view
    tmp = tempfile.mkdtemp(prefix='DoroMotion_')
    try:
        make_model(tmp)
        got = []
        # 不创建 QOpenGLWidget（离屏没有 GL 上下文），把回调绑到普通对象上测逻辑
        class Stub:
            pass
        c = Stub()
        c._on_motion_start = live2d_view.Live2DCanvas._on_motion_start.__get__(c, Stub)
        c._play_fallback = live2d_view.Live2DCanvas._play_fallback.__get__(c, Stub)
        c.rel_path = tmp
        c.voice_enabled = True
        c.voice_fallback = False
        c.voice_callback = lambda p, g, n: got.append((p, g, n))
        c._audio_info = None
        c._last_sound = ''

        class MockModel:
            def GetMotionSound(self, group, no):
                return {'TapBody': 'sounds/bye.mp3',
                        'Idle': 'sounds/hello.wav'}.get(group, '')

        c.model = MockModel()
        c._on_motion_start('TapBody', 0)
        check('动作回调取到对应配音',
              len(got) == 1 and got[0][0].endswith('bye.mp3') and got[0][1] == 'TapBody',
              got)
        got.clear()
        c._on_motion_start('Idle', 0)
        check('不同动作取到不同配音', len(got) == 1 and got[0][0].endswith('hello.wav'))
        got.clear()
        c.voice_fallback = True
        c.model = type('NoSound', (), {'GetMotionSound': lambda s, g, n: ''})()
        c._on_motion_start('Silent', 0)
        check('没绑定时按开关回退到包内音频', len(got) == 1, got)
        got.clear()
        c.voice_fallback = False
        c._on_motion_start('Silent', 0)
        check('回退关掉后不出声', not got)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_ui():
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QApplication, QLabel
    app = QApplication.instance() or QApplication(sys.argv)
    import setup_ui
    cfg = {'ui_scale': 1.0}
    d = setup_ui.SettingsDialog(cfg, None)
    d._ensure_all_tabs()   # v2.9.1 起页签懒加载，测试要访问全部控件
    check('设置中心有最大化按钮', bool(d.windowFlags() & Qt.WindowMaximizeButtonHint))
    check('设置中心去掉了无用的帮助问号',
          not bool(d.windowFlags() & Qt.WindowContextHelpButtonHint))
    check('设置中心可以拉伸（非固定尺寸）',
          d.minimumWidth() < 1180 and d.maximumWidth() >= 16777215,
          '%d / %d' % (d.minimumWidth(), d.maximumWidth()))
    check('11 个标签页都还在', d.tabs.count() == 11, d.tabs.count())
    check('界面缩放下拉存在', len(setup_ui.UI_SCALES) == len(
        [d.cb_ui_scale.itemData(i) for i in range(d.cb_ui_scale.count())]))
    check('模型语音开关/音量/清单都在',
          all(hasattr(d, k) for k in ('c_l2d_voice', 'c_l2d_fallback',
                                      's_l2d_vol', 'l_voice_info')))
    setup_ui.set_ui_scale(1.5, apply=True)
    check('缩放后字号换算正确', setup_ui.F(16) == 24, setup_ui.F(16))
    scaled = [w.styleSheet() for w in d.tabs.widget(1).findChildren(QLabel)
              if 'font-size:' in w.styleSheet()]
    check('已打开窗口的内联字号同步放大',
          any('font-size:28px' in s for s in scaled), scaled[:2])
    setup_ui.set_ui_scale(1.0, apply=True)

    # 聊天框 / 告警卡：Qt.Tool 才不会在任务栏多出一个窗口
    import doro_pet
    check('聊天框带 Qt.Tool 标志',
          bool(doro_pet.ChatBubble.__init__.__code__.co_consts and
               'Qt.Tool' in open(os.path.join(ROOT, 'doro_pet.py'),
                                 encoding='utf-8').read().split(
                   'class ChatBubble')[1].split('def build_ui')[0]))
    check('告警卡带 Qt.Tool 标志',
          'Qt.Tool' in open(os.path.join(ROOT, 'doro_pet.py'),
                            encoding='utf-8').read().split(
              'class AlertCard')[1].split('def show_alert')[0])


if __name__ == '__main__':
    print('=== Live2D 语音解析 ===')
    test_describe()
    print('=== LPK 加密音频还原 ===')
    test_lpk_audio()
    print('=== 动作回调音画同步 ===')
    test_motion_callback()
    print('=== 界面缩放 / 无任务栏窗口 ===')
    test_ui()
    ok = sum(1 for _, v, _ in RESULTS if v)
    print('\n汇总：%d/%d 通过' % (ok, len(RESULTS)))
    sys.exit(0 if ok == len(RESULTS) else 1)
