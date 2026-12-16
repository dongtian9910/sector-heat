# -*- coding: utf-8 -*-
"""Send the daily briefing email via QQ Mail SMTP (SSL 465).

Env:
  QQ_EMAIL      sender / login account, e.g. 309667244@qq.com
  QQ_SMTP_CODE  QQ Mail SMTP authorization code (NOT the login password)
  MAIL_TO       optional comma separated recipients, defaults to QQ_EMAIL
  SITE_URL      dashboard link shown in the email
Args:
  --report YYYY-MM-DD   optional, defaults to latest report
  --filled a,b          caught-up dates to mention
  --dry-run             print subject/text instead of sending
"""
import html
import os
import re
import smtplib
import sys
from datetime import datetime
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import REPORTS, load_json  # noqa: E402

SITE_URL = os.environ.get("SITE_URL", "https://dongtian9910.github.io/sector-heat/").rstrip("/") + "/"
DISCLAIMER = "数据来源：同花顺公开行情页面。本邮件由程序自动生成，不构成投资建议。"


def esc(s):
    return html.escape(str(s or ""))


def pct(v, digits=2):
    try:
        return f"{float(v):+.{digits}f}%"
    except Exception:
        return "—"


def yi(v):
    if v is None:
        return "—"
    try:
        return f"{float(v):+.2f} 亿"
    except Exception:
        return "—"


def md(ds):
    return f"{int(ds[5:7])}月{int(ds[8:10])}日"


def short_names(items, n=6):
    names = [x["name"] for x in (items or [])][:n]
    if not names:
        return "无"
    more = len(items or []) - len(names)
    return "、".join(names) + (f" 等 {len(items)} 个" if more > 0 else "")


def why_text(x, limit=95):
    """One-line catalyst explanation taken from the sector's reasons."""
    reasons = x.get("reasons") or []
    by_type = {}
    for r in reasons:
        by_type.setdefault(r.get("type"), r.get("text") or "")
    lu = x.get("limit_up_hits") or []
    news = x.get("news_hits") or []

    def clip(t):
        t = re.sub(r"\s+", " ", t or "").strip()
        return t if len(t) <= limit else t[: limit - 1] + "…"

    if lu:
        parts = []
        for h in lu[:2]:
            rs = re.sub(r"\+", "+", (h.get("reason") or "").strip())
            rs = "+".join(rs.split("+")[:2])
            seg = f"{h['name']}（{h.get('days', '')}）：{rs or '涨停'}"
            parts.append(seg)
        return clip("涨停：" + "；".join(parts))
    t = by_type.get("涨停") or ""
    if t:
        t = re.sub(r"^板块内 \d+ 只涨停股给出直接催化 — ", "", t)
        return clip(t)
    strong = [n for n in news if n.get("weight", 0) >= 3]
    if strong:
        return clip("消息：" + strong[0]["title"])
    neg = re.compile(r"不从事|未开展|澄清|异动|风险提示|终止|减持|立案|处罚|问询|关注函|退市")
    related = [n for n in news if n.get("weight", 0) == 2 and not neg.search(n.get("title") or "")]
    if related:
        return clip("产业链相关：" + related[0]["title"])
    t = by_type.get("消息") or ""
    if t:
        return clip(t)
    t = by_type.get("解读") or ""
    if t:
        return clip(t)
    return "无直接涨停或强快讯催化，资金/龙头带动"


def build(report, filled=None):
    ds = report["date"]
    d_cn = md(ds)
    brief = report.get("brief") or {}
    headline = re.sub(r"^\d{4}-\d{2}-\d{2}\s*", "", brief.get("headline") or "")
    m = report.get("market") or {}
    rot = report.get("rotation") or {}
    indices = report.get("indices") or []
    hi = report.get("hot_industry") or []
    hc = report.get("hot_concept") or []
    caught = report.get("caught_up") or report.get("session") == "盘后补录"

    if caught and headline.startswith("盘后补录："):
        subject = f"【板块温度】{d_cn}盘后补录：{headline[len('盘后补录：'):]}"
    elif report.get("session") == "盘中快照":
        subject = f"【板块温度】{d_cn}盘中快照：{headline}"
    else:
        subject = f"【板块温度】{d_cn}复盘：{headline}"

    # ---------------- plain text
    t = [f"板块温度 · {d_cn}复盘", "", headline, ""]
    if indices:
        t.append("指数：" + " ｜ ".join(f"{i['name']} {pct(i['pct'])}" for i in indices))
    if m:
        diff = (m.get("limit_up") or 0) - (m.get("limit_up_prev") or 0) if m.get("limit_up_prev") is not None else None
        s = f"情绪：涨停 {m.get('limit_up', '—')} 家"
        if diff is not None:
            s += f"（较前日 {diff:+d} 家）"
        if m.get("open_num") is not None and m.get("limit_up") is not None:
            s += f"，炸板率约 {(m['open_num'] / max(m['limit_up'] + m['open_num'], 1) * 100):.0f}%"
        s += f"，最高板 {m.get('max_board', '—')}"
        t.append(s)
    t.append("")
    if hi:
        t.append(f"一、热门行业 Top {min(5, len(hi))}")
        for x in hi[:5]:
            line = f"{x['rank']}. {x['name']}  {pct(x['pct'])}"
            if x.get("net_inflow") is not None:
                line += f"  净流入 {yi(x['net_inflow'])}"
            if x.get("amount") is not None:
                line += f"  成交 {x['amount']:.0f} 亿"
            line += f"  涨停 {len(x.get('limit_up_hits') or [])} 家"
            t.append(line)
            t.append(f"   为什么火：{why_text(x)}")
        t.append("")
    if hc:
        t.append(f"二、热门概念 Top {min(5, len(hc))}")
        for x in hc[:5]:
            line = f"{x['rank']}. {x['name']}  {pct(x['pct'])}"
            if x.get("net_inflow") is not None:
                line += f"  净流入 {yi(x['net_inflow'])}"
            line += f"  涨停 {len(x.get('limit_up_hits') or [])} 家"
            t.append(line)
            t.append(f"   为什么火：{why_text(x)}")
        t.append("")
    if rot.get("has_prev"):
        new_names = short_names(rot.get("new"))
        drop_names = short_names(rot.get("dropped"))
        t.append(f"三、轮动：新晋 {new_names}；退潮 {drop_names}")
        t.append("")
    if filled:
        t.append("补录：本次补齐 " + "、".join(md(d) for d in filled) +
                 "（盘后补录口径，不含当日主力资金流），看板历史记录已同步更新。")
        t.append("")
    t.append(f"在线看板（含每个板块“为什么火”的完整拆解与历史回看）：{SITE_URL}")
    t.append(DISCLAIMER)
    text = "\n".join(t)

    # ---------------- html
    C = {"bg": "#f4f6f8", "card": "#ffffff", "ink": "#16202a", "sub": "#5b6b7c",
         "line": "#e3e8ee", "accent": "#c0392b", "accent_bg": "#fdf2f0", "green": "#1e8e5a"}
    h = []
    h.append(f'<div style="margin:0;padding:24px 12px;background:{C["bg"]};font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',\'PingFang SC\',\'Microsoft YaHei\',sans-serif;color:{C["ink"]};">')
    h.append(f'<div style="max-width:680px;margin:0 auto;">')
    # header
    h.append(f'<div style="background:#11161c;color:#fff;border-radius:14px 14px 0 0;padding:22px 24px;">')
    h.append(f'<div style="font-size:12px;letter-spacing:2px;color:#f2a08f;font-weight:700;">板块温度 · 同花顺热门板块复盘</div>')
    h.append(f'<div style="font-size:24px;font-weight:800;margin-top:8px;line-height:1.35;">{esc(d_cn)}：{esc(headline)}</div>')
    h.append(f'<div style="font-size:12px;color:#9fb0c0;margin-top:10px;">{"盘后补录口径" if caught else esc(report.get("session") or "收盘复盘")} · 生成于 {esc(report.get("generated_at", ""))}</div>')
    h.append('</div>')
    h.append(f'<div style="background:{C["card"]};padding:20px 24px;border-left:1px solid {C["line"]};border-right:1px solid {C["line"]};">')
    # indices
    if indices:
        cells = "".join(
            f'<td style="padding:8px 4px;">'
            f'<div style="padding:8px 6px;text-align:center;background:{C["accent_bg"]};border-radius:8px;">'
            f'<div style="font-size:12px;color:{C["sub"]};">{esc(i["name"])}</div>'
            f'<div style="font-size:16px;font-weight:700;margin-top:2px;">{esc(fmt_pct(i["pct"]))}</div>'
            f'</div></td>'
            for i in indices)
        h.append(f'<table style="width:100%;border-collapse:separate;border-spacing:0;"><tr>{cells}</tr></table>')
    # sentiment
    if m:
        diff = (m.get("limit_up") or 0) - (m.get("limit_up_prev") or 0) if m.get("limit_up_prev") is not None else None
        s1 = f"涨停 <b>{m.get('limit_up', '—')}</b> 家"
        if diff is not None:
            s1 += f"（较前日 <b>{diff:+d}</b> 家）"
        if m.get("open_num") is not None and m.get("limit_up") is not None:
            s1 += f" · 炸板率约 <b>{(m['open_num'] / max(m['limit_up'] + m['open_num'], 1) * 100):.0f}%</b>"
        s1 += f" · 最高板 <b>{esc(m.get('max_board', '—'))}</b>"
        h.append(f'<div style="margin-top:14px;font-size:14px;background:#f7f9fb;border:1px solid {C["line"]};border-radius:8px;padding:10px 14px;">情绪：{s1}</div>')

    def sector_block(title, rows, show_amount, show_flow):
        out = [f'<div style="margin-top:22px;font-size:15px;font-weight:800;border-left:4px solid {C["accent"]};padding-left:8px;">{esc(title)}</div>']
        for x in rows:
            flow = f' · 净流入 {esc(yi(x.get("net_inflow")))}' if show_flow and x.get("net_inflow") is not None else ""
            amt = f' · 成交 {x["amount"]:.0f} 亿' if show_amount and x.get("amount") is not None else ""
            lu_n = len(x.get("limit_up_hits") or [])
            out.append(
                f'<div style="margin-top:12px;padding:12px 14px;border:1px solid {C["line"]};border-radius:10px;">'
                f'<div style="font-size:15px;font-weight:700;">'
                f'<span style="display:inline-block;min-width:24px;color:{C["sub"]};">{x["rank"]}</span>{esc(x["name"])}'
                f'<span style="margin-left:8px;color:{C["accent"]};font-weight:700;">{esc(fmt_pct(x["pct"]))}</span>'
                f'<span style="margin-left:8px;font-size:12px;color:{C["sub"]};font-weight:400;">{esc(f"涨停 {lu_n} 家{flow}{amt}")}</span>'
                f'</div>'
                f'<div style="margin-top:6px;font-size:13px;color:#34424f;line-height:1.65;">{esc(why_text(x, 120))}</div>'
                f'</div>')
        return "".join(out)

    if hi:
        h.append(sector_block(f"热门行业 Top {min(5, len(hi))}", hi[:5], True, True))
    if hc:
        h.append(sector_block(f"热门概念 Top {min(5, len(hc))}", hc[:5], False, True))
    if rot.get("has_prev"):
        new_names = short_names(rot.get("new"))
        drop_names = short_names(rot.get("dropped"))
        h.append(f'<div style="margin-top:22px;font-size:15px;font-weight:800;border-left:4px solid {C["accent"]};padding-left:8px;">轮动对比</div>')
        h.append(f'<div style="margin-top:10px;font-size:13px;line-height:1.9;color:#34424f;">'
                 f'<span style="display:inline-block;background:#eef8f2;color:{C["green"]};font-weight:700;border-radius:4px;padding:0 6px;margin-right:6px;">新晋</span>{esc(new_names)}<br>'
                 f'<span style="display:inline-block;background:#f3f4f6;color:#5b6b7c;font-weight:700;border-radius:4px;padding:0 6px;margin-right:6px;">退潮</span>{esc(drop_names)}</div>')
    if filled:
        h.append(f'<div style="margin-top:16px;font-size:12px;color:{C["sub"]};background:#fffaf0;border:1px solid #f5e2b8;border-radius:8px;padding:10px 12px;">'
                 f'补录：本次补齐 {"、".join(esc(md(d)) for d in filled)}（盘后补录口径，不含当日主力资金流），看板历史记录已同步更新。</div>')
    h.append(f'<div style="margin-top:24px;text-align:center;">'
             f'<a href="{esc(SITE_URL)}" style="display:inline-block;background:{C["accent"]};color:#fff;text-decoration:none;font-size:14px;font-weight:700;padding:12px 26px;border-radius:8px;">打开「板块温度」在线看板 →</a>'
             f'<div style="margin-top:8px;font-size:12px;color:{C["sub"]};">每个板块的资金、涨停梯队、快讯催化与 12 日热力图都在里面</div></div>')
    h.append(f'<div style="margin-top:20px;padding-top:12px;border-top:1px solid {C["line"]};font-size:11px;color:{C["sub"]};line-height:1.7;">{esc(DISCLAIMER)}<br>看板地址：{esc(SITE_URL)}</div>')
    h.append('</div>')
    h.append(f'<div style="height:10px;background:#11161c;border-radius:0 0 14px 14px;"></div>')
    h.append('</div></div>')
    return subject, text, "".join(h)


def fmt_pct(v):
    try:
        return f"{float(v):+.2f}%"
    except Exception:
        return "—"


def send(subject, text, html_body, sender, code, to_list):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"] = formataddr((str(Header("板块温度", "utf-8")), sender))
    msg["To"] = ", ".join(to_list)
    msg["Date"] = datetime.now().strftime("%a, %d %b %Y %H:%M:%S +0800")
    msg.attach(MIMEText(text, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))
    srv = smtplib.SMTP_SSL("smtp.qq.com", 465, timeout=30)
    try:
        srv.login(sender, code)
        srv.sendmail(sender, to_list, msg.as_string())
    finally:
        try:
            srv.quit()
        except Exception:
            pass


def main():
    args = sys.argv[1:]
    target = None
    filled = []
    dry = "--dry-run" in args
    if "--report" in args:
        target = args[args.index("--report") + 1]
    if "--filled" in args:
        raw = args[args.index("--filled") + 1].strip()
        filled = [x.strip() for x in re.split(r"[,，\s]+", raw) if re.match(r"^\d{4}-\d{2}-\d{2}$", x.strip())]
    stale_ok = "--skip-if-stale" in args
    if not target:
        reports = sorted(REPORTS.glob("*.json"))
        if not reports:
            print("[mail] no reports found")
            return 1
        target = reports[-1].stem
    force_mail = (os.environ.get("MAIL_FORCE") or "").strip().lower() in ("1", "true", "yes", "on")
    if stale_ok and not force_mail:
        today = os.environ.get("TODAY_OVERRIDE") or datetime.now().strftime("%Y-%m-%d")
        if target != today:
            print(f"[mail] 最新报告为 {target}，今天（{today}）休市或数据尚未更新，跳过发信以免重复推送。")
            return 0
    report = load_json(REPORTS / f"{target}.json")
    if not report:
        print(f"[mail] report {target} missing")
        return 1
    subject, text, html_body = build(report, filled)
    if dry:
        print("SUBJECT:", subject)
        print("-" * 60)
        print(text)
        return 0
    sender = (os.environ.get("QQ_EMAIL") or "").strip()
    code = (os.environ.get("QQ_SMTP_CODE") or "").strip()
    to_raw = (os.environ.get("MAIL_TO") or "").strip() or sender
    to_list = [x.strip() for x in re.split(r"[,;，；\s]+", to_raw) if "@" in x]
    if not sender or not code or not to_list:
        print("[mail] 未配置 QQ_EMAIL / QQ_SMTP_CODE（或 MAIL_TO 无效），跳过发信。"
              "请在 GitHub 仓库 Settings → Secrets and variables → Actions 中添加后重跑。")
        return 0
    send(subject, text, html_body, sender, code, to_list)
    print(f"[mail] sent {subject} -> {', '.join(to_list)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
