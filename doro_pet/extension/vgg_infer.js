// vgg_infer.js —— VGG 风格 CNN 纯 JS 前向推理
// 输入：可疑字符串 → 16×16 灰度"文本图像"（字符码点归一化，行优先折行填满）
// 网络：Conv(3x3,8)→ReLU→MaxPool→Conv(3x3,16)→ReLU→MaxPool→FC→2 类（VGG 块结构缩小版）
// 权重由 train_vgg.py 训练后导出到 vgg_weights.js
(function () {
  'use strict';

  const SIZE = 16;
  const WEIGHTS = (typeof WRG_WEIGHTS !== 'undefined') ? WRG_WEIGHTS : null;

  function textToImage(str) {
    const img = new Float32Array(SIZE * SIZE);
    let n = 0;
    for (const ch of str) {
      const code = ch.codePointAt(0);
      img[n++] = (code & 0xff) / 255.0;      // 低 8 位归一化
      if (n >= SIZE * SIZE) break;
    }
    // 不足处填 0（黑），类灰度图留白
    return img;
  }

  function conv2d(img, W, b, outH, outW) {
    // 简化 same-padding 3x3 卷积（边界补 0）
    const kw = W.length, kh = W[0].length, ch = W[0][0].length;
    const out = new Float32Array(outH * outW);
    for (let oy = 0; oy < outH; oy++) {
      for (let ox = 0; ox < outW; ox++) {
        let sum = b[0];
        for (let ky = 0; ky < kh; ky++) {
          for (let kx = 0; kx < kw; kx++) {
            const iy = oy + ky - 1, ix = ox + kx - 1;
            if (iy < 0 || ix < 0 || iy >= outH + 2 - (kh - 1) || ix >= outW + 2 - (kw - 1)) continue;
            for (let c = 0; c < ch; c++) {
              const iidx = (iy * outW + ix) * ch + c;
              sum += W[ky][kx][c] * img[iidx];
            }
          }
        }
        out[oy * outW + ox] = sum;
      }
    }
    return out;
  }

  // 精确实现：input 为 H*W*C 的 HWC 数组
  function conv(input, H, W, C, Wt, b, stride) {
    const K = 3;
    const outH = Math.floor((H - K) / stride) + 1;
    const outW = Math.floor((W - K) / stride) + 1;
    const outN = Wt.length; // 输出通道数
    const out = new Float32Array(outH * outW * outN);
    for (let oy = 0; oy < outH; oy++) {
      for (let ox = 0; ox < outW; ox++) {
        for (let oc = 0; oc < outN; oc++) {
          let sum = b[oc];
          for (let ky = 0; ky < K; ky++) {
            for (let kx = 0; kx < K; kx++) {
              const iy = oy * stride + ky, ix = ox * stride + kx;
              for (let ic = 0; ic < C; ic++) {
                sum += Wt[oc][ky][kx][ic] * input[(iy * W + ix) * C + ic];
              }
            }
          }
          out[(oy * outW + ox) * outN + oc] = Math.max(0, sum); // ReLU
        }
      }
    }
    return { data: out, H: outH, W: outW, C: outN };
  }

  function maxpool2(x) {
    const { data, H, W, C } = x;
    const oH = Math.floor(H / 2), oW = Math.floor(W / 2);
    const out = new Float32Array(oH * oW * C);
    for (let oy = 0; oy < oH; oy++) {
      for (let ox = 0; ox < oW; ox++) {
        for (let c = 0; c < C; c++) {
          let m = -Infinity;
          for (let dy = 0; dy < 2; dy++)
            for (let dx = 0; dx < 2; dx++)
              m = Math.max(m, data[((oy * 2 + dy) * W + (ox * 2 + dx)) * C + c]);
          out[(oy * oW + ox) * C + c] = m;
        }
      }
    }
    return { data: out, H: oH, W: oW, C };
  }

  function predict(str) {
    if (!WEIGHTS) return { hit: false, prob: 0, sample: str, note: '模型未加载' };
    // 1×16×16 灰度 → 复制 3 通道（模拟 VGG 的 RGB 输入）
    const g = textToImage(str);
    let x = new Float32Array(16 * 16 * 3);
    for (let i = 0; i < 16 * 16; i++) { x[i * 3] = g[i]; x[i * 3 + 1] = g[i]; x[i * 3 + 2] = g[i]; }
    let t = { data: x, H: 16, W: 16, C: 3 };
    t = maxpool2(conv(t.data, t.H, t.W, t.C, WEIGHTS.conv1_w, WEIGHTS.conv1_b, 1)); // 8x8x8
    t = maxpool2(conv(t.data, t.H, t.W, t.C, WEIGHTS.conv2_w, WEIGHTS.conv2_b, 1)); // 4x4x16
    // FC：展平 → 2 类
    const flat = t.data;
    const logits = [0, 0];
    for (let o = 0; o < 2; o++) {
      let s = WEIGHTS.fc_b[o];
      for (let i = 0; i < flat.length; i++) s += WEIGHTS.fc_w[o][i] * flat[i];
      logits[o] = s;
    }
    const m = Math.max(logits[0], logits[1]);
    const e0 = Math.exp(logits[0] - m), e1 = Math.exp(logits[1] - m);
    const pMal = e1 / (e0 + e1); // 类别 1 = 恶意
    return { hit: pMal >= 0.9, prob: pMal, sample: str };
  }

  window.WRG_VGG = { predict };
})();
