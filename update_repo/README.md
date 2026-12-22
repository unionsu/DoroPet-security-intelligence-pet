# DoroPet 公共更新索引

Doro 智能安全桌宠的**多人发布更新源**。任何有本仓库写权限的组员都能发布自己的版本，全体客户端会自动收到 `version_code` 最高的那一份。

## 架构

```
全体客户端 (upd_url 固定不变)
      │ 查更新
      ▼
旧站 update.json（跳板，永久不动）
      │ redirect
      ▼
本仓库 index.json（列出所有成员清单）
      │ 取 version_code 最大
      ▼
manifests/<人名>.json → exe_url → 下载 + SHA256 校验
```

客户端 v2.9.6 起支持 `redirect` 跳板（最多 3 跳、防成环）与 `index` 多清单择优（最多 16 份）。旧版客户端忽略 `redirect` 字段，仍按普通清单升级。

## 谁可以发布

**只有本仓库的 collaborator**。这不是"互联网任何人可写"——谁控制更新源，谁就能让所有人的桌宠替换成他的 exe。客户端目前只做 SHA256 完整性校验，**不验证发布者签名**，所以仓库写权限就是最高信任边界。请只把权限给组员本人，并开启 PR review。

## 发布新版本（3 步）

1. 打包出新 exe，上传到一个**公开 HTTPS 地址**（推荐 GitHub Releases 的 asset，例如
   `https://github.com/unionsu/doropet-updates/releases/download/v2.9.7/DoroPet.exe`）。
   客户端允许任意 https，会自动跟随 302 并校验最终地址。
2. 认领一个槽位 `manifests/member-a.json` ~ `member-d.json`（在 `manifests/README.md` 里登记），
   然后运行：
   ```
   python scripts/publish.py <新exe路径> --exe-url <公开HTTPS地址> ^
       --code 297 --slot member-a --notes "这次改了什么"
   ```
   脚本会自动算 `sha256` / `size`，并拒绝版本号回退、非 HTTPS 地址。
3. 提交并 push。`python scripts/validate.py` 会在 CI 里自动校验所有清单。

**不要改 `index.json`**（除非有新组员加入需要加一行）；各人只改自己那份清单，互不覆盖。

## 版本号规则

- `version_code` 是整数，**必须严格递增**（当前基线 297）。客户端只比较这个数字，`2.9.7` / `297` 这种对应关系由发布者自己保持一致。
- `min_version_code` 保持 0，除非明确要挡住过旧的客户端。
- `sha256` 和 `size` 由脚本算，绝不手写；客户端逐字节校验，不匹配就丢弃下载内容。
- 更新包 ≤ 300 MB，实际约 11 MB。

## 客户端侧行为

下载落到 `%APPDATA%\DoroPet\updates\DoroPet.exe.new`，**下次启动**原子替换程序目录的 `DoroPet.exe`，并保留 `.bak` 供一键回滚。任何失败都不影响桌宠原有功能；跳板目标不可用时客户端会回退到跳板自身的清单。

## 文件说明

| 文件 | 作用 |
|---|---|
| `index.json` | 成员清单 URL 列表，新组员才需要改 |
| `manifests/official.json` | 官方基线 2.9.7，通常不动 |
| `manifests/member-*.json` | 组员各自的清单槽位 |
| `scripts/publish.py` | 生成/更新自己的清单（零第三方依赖） |
| `scripts/validate.py` | 校验全部清单与索引一致性 |
| `.github/workflows/validate.yml` | push / PR 时自动跑校验 |
| `market/index.json` | 插件市场的在线目录（schema 1）；客户端只展示条目，不执行远程给的下载地址 |

## 红线

- 不要把 API Key、DPAPI 密文、`config.json` 之类的用户数据放进本仓库。
- 不要把 `exe_url` 写成 `http://` 公网地址（客户端白名单会拒绝，仅本机回环允许 http）。
- 不要删除或改动旧站的 `update.json`：所有已发出的客户端都指着它，它是永久跳板。


## 插件市场目录（market/index.json）

Doro 设置中心 →「🛒 插件市场」启动时先显示随程序打包的内置目录，再在后台拉
`https://raw.githubusercontent.com/unionsu/doropet-updates/main/market/index.json`；
拉不到就继续用内置目录，不影响使用。

- 改插件展示信息（名称、简介、版本、风险提示、上下架）：编辑 `market/index.json` 的 `plugins` 列表。
- 字段：`id` / `name` / `icon` / `type`（`edge_extension` 或 `builtin`）/ `version` / `summary` /
  `description` / `author` / `size` / `tags` / `risk` / `permissions` / `requirements` / `changelog`。
- **安全边界**：远程目录只能决定「展示哪些条目」。可安装的浏览器插件永远是随主程序打包的内置源码，
  目录里的远程地址 / 命令不会被执行；不受支持的类型会被客户端跳过。
