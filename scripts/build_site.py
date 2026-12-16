# -*- coding: utf-8 -*-
"""Build the standalone dashboard (site/index.html) from collected data."""
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA, HISTORY, REPORTS, ROOT, SITE, load_json, save_json  # noqa: E402


def main():
    tpl = (Path(__file__).resolve().parent / "template.html").read_text(encoding="utf-8")
    reports = {}
    for p in sorted(REPORTS.glob("*.json")):
        r = load_json(p)
        if r:
            reports[p.stem] = r
    history = {}
    for p in sorted(HISTORY.glob("*.json")):
        r = load_json(p)
        if r and p.stem not in reports:
            history[p.stem] = r
    dates = load_json(DATA / "dates.json", []) or []
    kline = load_json(DATA / "kline_pack.json", {}) or {"dates": [], "industries": {}, "concepts": {}}
    # 日期以实际可用报告为准
    dates = [d for d in dates if d["date"] in reports or d["date"] in history]
    payload = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "source": "同花顺",
        "dates": dates,
        "reports": reports,
        "history": history,
        "kline": kline,
    }
    blob = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = tpl.replace("/*__PAYLOAD__*/", blob)
    SITE.mkdir(parents=True, exist_ok=True)
    (SITE / "index.html").write_text(html, encoding="utf-8")
    save_json(SITE / "data.json", payload)
    # 最新一期文字简报
    if reports:
        latest = sorted(reports)[-1]
        md = DATA / "daily" / f"{latest}.md"
        if md.exists():
            shutil.copyfile(md, SITE / "latest.md")
    print(f"[build] site/index.html {len(html) / 1024:.0f} KB | reports {len(reports)} | history {len(history)} | dates {len(dates)}")


if __name__ == "__main__":
    main()
