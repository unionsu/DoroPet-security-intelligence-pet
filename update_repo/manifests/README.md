# 清单槽位登记

每人认领一个槽位，**只改自己那份文件**，互不覆盖。客户端会从 `index.json` 里取 `version_code` 最大的一份。

| 槽位 | 认领人 | 状态 |
|---|---|---|
| `official.json` | 官方基线（勿改） | 2.9.6 / 296 |
| `member-a.json` | 待认领 | 占位 296 |
| `member-b.json` | 待认领 | 占位 296 |
| `member-c.json` | 待认领 | 占位 296 |
| `member-d.json` | 待认领 | 占位 296 |

新组员加入时：复制一份占位清单改名，在 `index.json` 里加一行 URL，并在这里登记认领人。

发布命令见仓库根目录 `README.md`。哈希与大小一律用 `scripts/publish.py` 生成，不要手写。
