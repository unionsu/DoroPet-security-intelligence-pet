# Doro 智能安全桌宠

> **一句话看懂**：一只趴在 Windows 桌面上的小桌宠。你把文件拖给它，它告诉你安不安全；同时盯着主机和浏览器，遇到危险会开口提醒，还能帮你整理下载目录，删错了能撤销。

一个跑在 Windows 桌面上的本地安全助手：桌宠是入口，背后做的是文件体检、主机监控、浏览器风险告警、可逆清理和受限的桌面智能体。

**30 秒看懂它能干嘛**

| 场景 | Doro 做什么 |
| --- | --- |
| 下载了个 `发票.pdf.exe` | 拖给它 → 体检卡：「这是伪装成 PDF 的安装器，来源不明，建议别双击」 |
| 复制了 `powershell -enc ...` | 粘贴前弹提醒，挡住「复制粘贴即中招」 |
| 下载目录堆了一堆安装包 | 一键整理向导：扫描 → 分类 → 预览去哪 → 确认移动，可撤销 |
| 想删文件又怕手滑 | 先进暂存区，点「撤销上次清理」还原 |
| 想加新功能 | 托盘「🛒 插件市场」自己挑着装 |
| 电脑卡了 / 空间快满了 | 主机监控 + 磁盘预警主动开口，顺带告诉你能清出多少 |

**课程小组项目。纯本地优先，出厂不带任何 API 密钥，不上传用户数据。**
**平台**：Windows 10/11 · Python 3 + PyQt5 · 全部数据留在本机

## 它能干什么

**桌宠本体**
- PyQt5 透明像素桌宠 / Live2D 模型，拖拽、待机动画、边缘吸附、置顶聊天框
- 大模型对话（没配 API Key 也能用全部本地功能，只是不能闲聊）
- 语音识别（faster-whisper-small）+ edge-tts 朗读，断网自动降级到系统 SAPI 离线 TTS

**文件管家**
- 拖文件给 Doro → 体检卡：看文件头判断真实类型、PE 导入表/签名、压缩包与 Office 清单、文本预览与内嵌网址
- 清理建议按「用没用过」分三档：最近打开、被别的程序占用、项目引用、重要标签都会减分
- 下载目录一键整理：扫描 → 分类 → 预览每个文件去哪 → 确认 → 移动 → 记撤销点
- 删除一律先进 Doro 暂存区，支持「撤销上次清理」
- DPAPI 加密的重要文件保险箱；批量体检汇总；体检结论交给模型说人话、支持追问

**安全防护**
- 本机 18777 接收 Edge 扩展（WebRiskGuard）风险告警，读写接口需 `X-Doro-Token`，CORS 只放行扩展来源
- 主机监控：CPU / 内存 / 进程 / 流量；启动项与计划任务一次性体检
- 剪贴板危险命令检测（3 秒一查）、危险命令护栏、12 类密钥脱敏
- 下载即体检、磁盘空间预警、告警折叠 + 本地周报、IP 防漏/代理体检
- 密码输入窗口自动闭眼、屏幕共享隐身提醒；AI 编码代理会话状态监视
- 告警降噪、同类合并；主动提醒（久坐 / 安装包堆积 / 备份）；定时安全汇报

**桌面智能体**
- 16 个受限白名单工具，动作类强制二次确认；越权规则拦截
- 任务卡带计划 / 确认骨架，多步任务带可回滚预览
- 长期记忆（偏好与事实）、备忘录与标注、截图问 Doro

**交付与扩展**
- 设置中心「🛒 插件市场」+ 托盘直达：内置 6 个插件，一键安装/卸载/查权限与风险
- Edge 插件一键安装助手：自动打开开发人员模式、检查装没装上
- 联网更新：HTTPS 清单 + SHA256 校验 + 下次启动替换；多清单取最大版本号
- `--status --json` 一页式状态快照，可接 CLI / MCP

## 目录结构

```
doro_pet/            主程序与全部业务模块（PyQt5）
  doro_pet.py        主窗口、托盘、本地 HTTP 服务
  doro_plus.py       增强包纯逻辑（整理/撤销/周报/记忆/保险箱/离线 TTS）
  doro_plus_ui.py    新功能面板（8 个页签，独立非模态窗口）
  doro_rivals.py     竞品能力移植（代理监视/脱敏/防漏/隐私守护）
  file_assistant.py  文件管家逻辑；file_ui.py 为其界面
  task_agent.py      受限工具白名单与执行器
  extension/         Edge 扩展源码（MV3）
  market/index.json  插件市场内置目录
  assets/            桌宠表情素材（二进制，见下方说明）
  build.spec         PyInstaller onedir 打包配置
dev_tests/           回归测试（脚本式，独立配置目录，不碰真实数据）
update_repo/         更新源仓库内容（清单、market 在线目录、校验脚本、CI）
scripts/             发布打包辅助脚本
```

## 快速开始

```bash
pip install PyQt5 psutil edge-tts sounddevice numpy requests
cd doro_pet
python doro_pet.py
```

不启动界面、只取状态快照：

```bash
python doro_pet.py --status --json
```

跑回归（务必用独立配置目录，别污染真实数据）：

```bash
set DOROPET_CONFIG_DIR=%TEMP%\doropet-test
cd dev_tests
python test_doro_plus.py
python test_doro_rivals.py
```

打包：

```bash
cd doro_pet
python -m PyInstaller build.spec --noconfirm
```

## 安全边界（重要）

- 出厂 `api_key` 为空，不读写用户 DPAPI Key；大模型能力由调用方传回调
- 本地 HTTP 只监听 `127.0.0.1:18777`，`http_token` 自动生成并落盘，`/ping` 公开、`/settings` 白名单不含 token
- 客户端更新只做 SHA256 完整性校验，**不验证发布者签名**；仓库写权限即最高信任边界
- 删除一律进暂存区或回收站，从不 `os.remove` 用户文件
- 远程数据只用于展示与版本比较，不执行远程地址
- 隐私守护只判窗口样式与进程名，不读输入内容、不截图、不 OCR；活动复盘只记脱敏后的窗口标题

## 二进制素材

`assets/` 下的表情图、图标已随仓库提交；`models/faster-whisper-small` 语音模型（约 141MB，单文件超过 GitHub 100MB 上限）未上传，从交付包获取后放到 `doro_pet/models/` 即可。历史构建产物（`dist_*`、`build_*`）同样不在仓库里。

## 更新源

在线更新与插件市场目录由独立仓库 `unionsu/doropet-updates` 提供；`update_repo/` 是它的待推内容，含 `index.json`、成员清单占位、`market/index.json`、`scripts/validate.py` 与 GitHub Actions 校验。

## 许可证

课程设计项目，暂未指定开源许可证；代码供学习与交流使用。
