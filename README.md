# 板块温度 · 同花顺热门板块每日复盘

每个交易日收盘后自动抓取同花顺公开数据，生成「热门行业 / 热门概念 + 为什么火」复盘看板，并把简报邮件推送到邮箱。全程跑在 GitHub Actions 上，不依赖任何人的电脑开机。

- 在线看板：https://dongtian9910.github.io/sector-heat/
- 历史归档：`data/reports/<date>.json`（完整复盘）、`data/history/<date>.json`（早期行情回测）
- 每日简报：`data/daily/<date>.md`

## 工作流

`.github/workflows/daily.yml`，周一至周五 16:15（北京时间）自动执行：

1. `scripts/catchup.py`：检查最近 12 个交易日有没有漏掉的日期，有则用板块指数K线 + 历史涨停池 + 快讯分页回放 + F10 概念映射补录为「盘后补录」日报（不含当日主力资金流）。
2. `scripts/collect.py`：抓取当日概念/行业资金流、涨停池、7×24 快讯、概念事件并完成归因与打分，写入 `data/reports/`、`data/daily/`。
3. `scripts/build_site.py`：生成单文件看板 `site/index.html`（内嵌全部数据）。
4. 自动提交 `data/` 变更，部署到 GitHub Pages。
5. `scripts/send_email.py`：读取当日报告，经 QQ 邮箱 SMTP 发送 HTML 简报邮件（休市日自动跳过，避免重复）。

也可以手动触发：仓库 Actions 页 → 板块温度 每日复盘 → Run workflow（workflow_dispatch），或向 `.trigger/` 目录提交任意文件。

## 邮件配置（一次性）

仓库 Settings → Secrets and variables → Actions → New repository secret：

| Secret | 说明 |
|---|---|
| `QQ_EMAIL` | 发件 QQ 邮箱，例如 `309667244@qq.com` |
| `QQ_SMTP_CODE` | QQ 邮箱 SMTP 授权码（QQ 邮箱网页版 → 设置 → 账号 → POP3/IMAP/SMTP → 生成授权码；不是登录密码） |
| `MAIL_TO` | 可选，收件人（多个用英文逗号分隔），不填则发给 `QQ_EMAIL` 自己 |

未配置时工作流照常更新看板，邮件步骤自动跳过。

## 脚本

| 脚本 | 作用 |
|---|---|
| `scripts/common.py` | 通用 HTTP / JSON / K 线工具（仅标准库） |
| `scripts/collect.py` | 每日采集 + 归因 + 打分 + 简报 |
| `scripts/backfill.py` | 历史 K 线和概念映射回填 |
| `scripts/catchup.py` | 漏跑交易日补录 |
| `scripts/build_site.py` + `scripts/template.html` | 看板构建 |
| `scripts/send_email.py` | 邮件简报（HTML + 纯文本） |

## 免责声明

数据来源为同花顺公开行情页面，仅作复盘参考，不构成投资建议。
