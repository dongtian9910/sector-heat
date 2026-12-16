# -*- coding: utf-8 -*-
"""Catch-up missed trading days (e.g. computer was off at 16:00).

What is recoverable after the fact from 同花顺 public endpoints:
  - sector / concept index P&L and turnover      -> board kline (48_xxxxxx, last N bars)
  - limit-up pool with reasons, streak, broken-board count -> historical date API
  - 7x24 news flashes                           -> paginated archive replay
  - stock -> concept mapping                    -> F10 (current snapshot, close enough)
What is NOT recoverable:
  - intraday concept / industry main-fund flow (money in/out, net inflow, leader, breadth)
So a caught-up day is written as a full-style report (mode=full, caught_up=true,
session=盘后补录) with reasons built from price/turnover + limit-up + news, and fund-flow
metrics left null (the page falls back to turnover).

Usage: python scripts/catchup.py [--date YYYY-MM-DD]   (--date forces one day)
"""
import re
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (DATA, HISTORY, RAW, REPORTS, clamp, http_json, load_json,  # noqa: E402
                    pmap, save_json, trade_bars, ts_to_str)
import backfill  # noqa: E402
import collect  # noqa: E402

KLINE_PACK = DATA / "kline_pack.json"


def dash(compact):
    return f"{compact[:4]}-{compact[4:6]}-{compact[6:]}"


def find_missing(force_date=None):
    """Return (recent_trading_dates_compact, missing_dates_compact)."""
    bars = trade_bars("sz_399001", 24)["bars"]
    dates = [b["date"] for b in bars]
    if force_date:
        return dates, [force_date.replace("-", "")]
    today = datetime.now().strftime("%Y%m%d")
    existing = {p.stem for p in REPORTS.glob("*.json")} | {p.stem for p in HISTORY.glob("*.json")}
    missing = []
    for d in dates[-12:]:
        if d >= today:
            continue
        if dash(d) in existing:
            continue
        missing.append(d)
    return dates, missing


# ------------------------------------------------------------------ replay news
def replay_news(target_dates, max_pages=70):
    starts = {d: datetime.strptime(d, "%Y-%m-%d").timestamp() for d in target_dates}
    ends = {d: s + 86400 for d, s in starts.items()}
    earliest = min(starts.values())
    buckets = {d: [] for d in target_dates}
    seen = set()
    for p in range(1, max_pages + 1):
        url = ("https://news.10jqka.com.cn/tapp/news/push/stock/?"
               f"page={p}&tag=&track=website&pagesize=100")
        try:
            j = http_json(url, ref="https://news.10jqka.com.cn/")
        except Exception as e:  # noqa
            print(f"[catchup] news page {p} fail: {str(e)[:60]}")
            break
        lst = ((j or {}).get("data") or {}).get("list") or []
        if not lst:
            break
        oldest = None
        for x in lst:
            nid = str(x.get("id", ""))
            ts = int(x.get("ctime") or 0)
            oldest = ts if oldest is None else min(oldest, ts)
            if nid in seen:
                continue
            seen.add(nid)
            for d in target_dates:
                if starts[d] <= ts < ends[d]:
                    buckets[d].append({
                        "id": nid,
                        "title": (x.get("title") or "").strip(),
                        "digest": re.sub(r"\s+", " ", x.get("digest") or "").strip(),
                        "url": x.get("url") or "",
                        "ctime": ts,
                        "time": ts_to_str(ts),
                        "tags": [t.get("name") for t in (x.get("tags") or []) if isinstance(t, dict)],
                        "stocks": [s for s in (x.get("stocks") or []) if isinstance(s, str)],
                    })
        print(f"[catchup] news page {p}: oldest {ts_to_str(oldest, '%m-%d %H:%M')}, "
              f"buckets {[len(buckets[d]) for d in target_dates]}")
        if oldest is not None and oldest < earliest:
            break
        time.sleep(0.18)
    for d in buckets:
        buckets[d].sort(key=lambda x: -x["ctime"])
    return buckets


# ------------------------------------------------------------------ helpers
def rank_rows(pack, d, cap, top_n, exclude=None):
    exclude = exclude or set()
    pos, other = [], []
    for code, v in pack.items():
        nm = v.get("name") or ""
        if not nm or nm in exclude or "ST" in nm.upper():
            continue
        pct = (v.get("pct") or {}).get(d)
        if pct is None:
            continue
        amt = (v.get("amount") or {}).get(d, 0) or 0
        score = clamp(pct / 4.0) * 60 + clamp(amt / cap) * 40
        row = {"code": code, "name": nm, "pct": pct, "amount": amt, "score": round(max(score, 0.0), 1)}
        (pos if pct > 0 else other).append(row)
    rows = pos if len(pos) >= 3 else pos + other
    rows.sort(key=lambda x: (-x["score"], -x["pct"]))
    return rows[:top_n]


def indices_for(ds):
    d = ds.replace("-", "")
    out = []
    for code, name, path in collect.INDEX_DEFS:
        try:
            bars = trade_bars(path, 24)["bars"]
            pos = next((i for i, b in enumerate(bars) if b["date"] == d), None)
            if pos is None or pos == 0:
                continue
            last, prev = bars[pos], bars[pos - 1]
            out.append({"code": code, "name": name, "price": round(last["close"], 2),
                        "pct": round((last["close"] / prev["close"] - 1) * 100, 2),
                        "amount": round(last["amount"] / 1e8, 1)})
        except Exception as e:  # noqa
            print("[catchup] index fail", name, str(e)[:60])
    return out


def open_count(ds):
    d = ds.replace("-", "")
    try:
        z = http_json("https://data.10jqka.com.cn/dataapi/limit_up/open_limit_pool?"
                      "page=1&limit=1&field=199112,10,9001,330323,330324,330325,9002,330329,133971,"
                      "133970,1968584,3475914&filter=HS,GEM2STAR&order_field=330324&order_type=0"
                      f"&date={d}",
                      ref="https://data.10jqka.com.cn/datacenterph/limitup/limtupInfo.html")
        return int((((z.get("data") or {}).get("page") or {}).get("total")) or 0)
    except Exception:
        return None


def count_up(pack, d, exclude=None):
    exclude = exclude or set()
    up = total = 0
    for _, v in pack.items():
        nm = v.get("name") or ""
        if nm in exclude or "ST" in nm.upper():
            continue
        pct = (v.get("pct") or {}).get(d)
        if pct is None:
            continue
        total += 1
        if pct > 0:
            up += 1
    return up, total


def hit_from(item, leader=""):
    return {"code": item["code"], "name": item["name"], "reason": item["reason"],
            "days": item["days"], "pct": round(item["pct"], 2),
            "is_leader": bool(leader) and item["name"] == leader}


def build_caught_reasons(s, kind):
    name, pct = s["name"], s["pct"]
    lu = s.get("limit_up_hits") or []
    news = s.get("news_hits") or []
    reasons = []
    # 1) 量价
    t = f"板块涨 {pct:+.2f}%，成交额 {s.get('amount', 0):.2f} 亿元"
    if s.get("leader"):
        t += f"，权重股 {s['leader']}（{s.get('leader_pct', 0):+.2f}%）"
    t += "。（事后补录：当日主力资金流与涨跌家数未保留，不可回溯）"
    reasons.append({"type": "资金", "text": t})
    # 2) 涨停
    if lu:
        parts = []
        for h in lu[:4]:
            seg = f"{h['name']}（{h.get('days', '')}"
            if h.get("is_leader"):
                seg += "，领涨"
            seg += f"）：{h['reason']}" if h.get("reason") else ""
            parts.append(seg)
        reasons.append({"type": "涨停", "text": f"板块内 {len(lu)} 只涨停股给出直接催化 — " + "；".join(parts) + "。"})
    # 3) 消息
    strong = [n for n in news if n.get("weight", 0) >= 3]
    related = [n for n in news if n.get("weight", 0) == 2]
    weak = [n for n in news if n.get("weight", 0) == 1]
    if strong:
        parts = [f"《{n['title']}》" + (f"：{n['digest'][:70]}…" if n.get("digest") else "") for n in strong[:2]]
        reasons.append({"type": "消息", "text": "直接催化 — " + "；".join(parts)})
    elif related:
        reasons.append({"type": "消息", "text": f"产业链相关快讯（间接）—《{related[0]['title']}》。"})
    elif weak:
        reasons.append({"type": "消息", "text": f"相关研报/快讯提及 —《{weak[0]['title']}》。"})
    # 4) 解读
    n_lu = len(lu)
    if n_lu >= 2 and strong:
        reasons.append({"type": "解读", "text": (
            f"涨停梯队与消息面共振：{strong[0]['title']}，叠加板块内 {n_lu} 只涨停股，"
            "属于消息+资金共振的主线方向，重点看次日高标能否继续晋级。")})
    elif strong:
        reasons.append({"type": "解读", "text": (
            f"消息驱动型：{strong[0]['title']}"
            + (f"，板块内另有 {n_lu} 只涨停跟随" if n_lu == 1 else "")
            + "，属于事件催化下的板块进攻，持续性看后续催化能否接力。")})
    elif n_lu >= 2:
        reasons.append({"type": "解读", "text": (
            f"涨停驱动型：{lu[0]['name']}（{lu[0].get('days', '')}）带动题材扩散，催化为“{lu[0]['reason']}”；"
            f"板块内共 {n_lu} 只涨停，但消息面暂无新增强催化，持续性取决于龙头连板高度与首板晋级率。")})
    elif n_lu == 1:
        reasons.append({"type": "解读", "text": (
            f"局部涨停带动型：仅 {lu[0]['name']}（{lu[0].get('days', '')}，{lu[0]['reason']}）涨停，"
            "扩散力度有限；同时无强快讯催化，更偏向资金推动的权重/龙头行情。")})
    else:
        reasons.append({"type": "解读", "text": (
            "资金/权重驱动型：当日无直接涨停股或强快讯催化，板块主要靠大市值权重与龙头带动，"
            "短线爆发力弱于涨停驱动型，跟踪资金能否连续流入。")})
    return reasons


def caught_summary(s, kind):
    name, pct = s["name"], s["pct"]
    lu = s.get("limit_up_hits") or []
    news = s.get("news_hits") or []
    head = f"{name}涨 {pct:.2f}%，成交额 {s.get('amount', 0):.2f} 亿元。"
    tail = []
    if lu:
        tail.append("涨停催化：" + "、".join(f"{h['name']}（{h.get('reason', '')}）" for h in lu[:3]))
    if news and news[0].get("weight", 0) >= 3:
        tail.append("消息面：" + news[0]["title"])
    elif news and news[0].get("weight", 0) == 2:
        tail.append("产业链相关：" + news[0]["title"])
    if not tail:
        tail.append("无直接涨停/快讯催化，属资金与权重带动的联动上涨")
    return head + " ".join(tail) + "。"


def rotation_apply(hot, prev_list, kind):
    prev_map = {x["name"]: x.get("rank", i) for i, x in enumerate(prev_list or [], 1)}
    new, cont, drop = [], [], []
    for c in hot:
        pr = prev_map.get(c["name"])
        c["prev_rank"] = pr
        c["rank_change"] = (pr - c["rank"]) if pr else None
        c["status"] = "延续" if pr else "新晋"
        (cont if pr else new).append({"name": c["name"], "type": c["type"], "rank": c["rank"],
                                      "prev_rank": pr, "pct": c["pct"]})
    cur = {c["name"] for c in hot}
    for n, r in prev_map.items():
        if n not in cur:
            drop.append({"name": n, "type": kind, "prev_rank": r})
    drop.sort(key=lambda x: x["prev_rank"] if x["prev_rank"] is not None else 99)
    return new, cont, drop


def md_caught(report):
    lines = [f"# {report['date']} 同花顺热门板块复盘（盘后补录）", "", f"> {report['brief']['headline']}", ""]
    lines.append(" ｜ ".join(f"{i['name']} {i['pct']:+.2f}%" for i in report["indices"]))
    lines.append("")
    for b in report["brief"]["highlights"]:
        lines.append(f"- {b}")
    lines += ["", "## 热门行业", "", "| 排名 | 板块 | 涨跌幅 | 成交额(亿) | 涨停 | 核心原因 |", "|---|---|---|---|---|---|"]
    for x in report["hot_industry"]:
        why = ""
        if x["limit_up_hits"]:
            why = "涨停：" + "；".join(f"{h['name']}({h['reason']})" for h in x["limit_up_hits"][:2])
        elif x["news_hits"]:
            why = "消息：" + x["news_hits"][0]["title"]
        else:
            why = "无直接催化，权重/资金带动"
        lines.append(f"| {x['rank']} | {x['name']} | {x['pct']:+.2f}% | {x['amount']:.1f} | "
                     f"{len(x['limit_up_hits'])} | {why[:90]} |")
    lines += ["", "## 热门概念", "", "| 排名 | 概念 | 涨跌幅 | 涨停 | 核心原因 |", "|---|---|---|---|---|"]
    for x in report["hot_concept"]:
        if x["limit_up_hits"]:
            why = "涨停：" + "；".join(f"{h['name']}({h['reason']})" for h in x["limit_up_hits"][:2])
        elif x["news_hits"]:
            why = "消息：" + x["news_hits"][0]["title"]
        else:
            why = "无直接催化，资金/龙头带动"
        lines.append(f"| {x['rank']} | {x['name']} | {x['pct']:+.2f}% | "
                     f"{len(x['limit_up_hits'])} | {why[:80]} |")
    lines += ["", report.get("note", ""), ""]
    return "\n".join(lines)


# ------------------------------------------------------------------ main
def main():
    force_date = None
    if "--date" in sys.argv:
        force_date = sys.argv[sys.argv.index("--date") + 1]
    dates, missing = find_missing(force_date)
    if not missing:
        print("[catchup] no missing trading days")
        return
    missing_ds = [dash(d) for d in missing]
    print("[catchup] missing trading days:", ", ".join(missing_ds))

    # ---- refresh kline pack far enough to cover the oldest missed day
    oldest_pos = dates.index(missing[0]) if missing[0] in dates else 0
    need = max(14, min(24, len(dates) - oldest_pos + 3))
    universe = load_json(DATA / "concept_universe.json", {}) or {}
    pack = backfill.build_kline_pack(universe, n=need, force=True, fresh_until=dates[-1])
    save_json(KLINE_PACK, pack)
    print(f"[catchup] kline pack refreshed: {len(pack['dates'])} dates, "
          f"ind {len(pack['industries'])}, con {len(pack['concepts'])}")

    # ---- replay news for missed dates
    news_by_date = replay_news(missing_ds)
    for ds in missing_ds:
        if news_by_date.get(ds):
            save_json(RAW / ds / "news_replayed.json", news_by_date[ds])

    cid_by_concept_code = {v["code"]: cid for cid, v in universe.items() if v.get("code")}
    cid_by_name = {v["name"]: cid for cid, v in universe.items()}
    name_by_cid = {cid: v["name"] for cid, v in universe.items()}
    code_by_cid = {cid: v["code"] for cid, v in universe.items()}
    intro_by_cid = {cid: v.get("intro", "") for cid, v in universe.items()}

    for d in missing:
        ds = dash(d)
        news = news_by_date.get(ds, [])
        print(f"\n[catchup] === filling {ds} (news {len(news)})")
        lu = collect.fetch_limit_up(ds)
        lu_items = lu["items"]
        pos = dates.index(d) if d in dates else -1
        prev_ds = dash(dates[pos - 1]) if pos > 0 else ""
        prev_total = 0
        if prev_ds:
            try:
                prev_total = collect.fetch_limit_up(prev_ds, limit=1, full=False).get("total", 0)
            except Exception:
                prev_total = 0
        # stock -> concepts (current F10 snapshot)
        stock_concepts = {}
        if lu_items:
            for code, lst in pmap(collect.fetch_stock_concepts, [x["code"] for x in lu_items], workers=8):
                stock_concepts[code] = lst

        # ---- rank industries / concepts on that day
        hi_rows = rank_rows(pack["industries"], d, 600, 6)
        hc_rows = rank_rows(pack["concepts"], d, 300, 6, exclude=collect.BLOCKLIST)

        hot_i = []
        for r in hi_rows:
            name = r["name"]
            item = dict(r, type="行业")
            # constituents (current snapshot) for exact limit-up mapping
            detail = None
            try:
                detail = collect.fetch_industry_detail(r["code"], pages=10)
            except Exception:
                detail = None
            members = set((detail or {}).get("constituents") or [])
            hits = []
            if members:
                hits = [hit_from(it) for it in lu_items if it["code"] in members]
            if not hits:
                kws = [k for k in collect.keywords_for(name) if len(k) >= 2]
                hits = [hit_from(it) for it in lu_items
                        if any(collect.kw_match(k, it["reason"]) for k in kws)]
            hits.sort(key=lambda h: -h["pct"])
            prim, alias = collect.keyword_sets(name)
            watch = [h["name"] for h in hits]
            nh, nw = collect.match_news(news, prim, alias, watch, 3, alias_strong=True)
            stock_list = (detail or {}).get("stocks") or []
            top = stock_list[0] if stock_list else None
            item.update({
                "net_inflow": None, "inflow": None, "outflow": None, "members": len(members) or None,
                "leader": "", "leader_pct": None,
                "limit_up_hits": hits[:6], "news_hits": nh, "news_weight": nw, "events": [],
                "keywords": prim + alias, "top_stocks": [], "intro": "",
            })
            item["reasons"] = build_caught_reasons(item, "行业")
            item["summary"] = caught_summary(item, "行业")
            hot_i.append(item)
            print(f"  [ind] {name} {r['pct']:+.2f}% amt {r['amount']:.0f} lu {len(hits)} news {len(nh)}")

        hot_c = []
        for r in hc_rows:
            name = r["name"]
            cid = cid_by_concept_code.get(r["code"]) or cid_by_name.get(name) or ""
            item = dict(r, type="概念", cid=cid)
            kws = collect.keywords_for(name)
            hits, seen_codes = [], set()
            for it in lu_items:
                exact = False
                for sc in stock_concepts.get(it["code"], []):
                    if sc.get("name") == name or sc.get("code") == r["code"]:
                        exact = True
                        break
                if not exact:
                    reason = it.get("reason") or ""
                    if name not in ("半导体",) and any(collect.kw_match(k, reason) for k in kws if len(k) >= 2):
                        core = re.sub(r"(概念|板块|指数)$", "", name)
                        exact = len(core) >= 3 and collect.kw_match(core, reason)
                if exact and it["code"] not in seen_codes:
                    seen_codes.add(it["code"])
                    hits.append(hit_from(it))
            hits.sort(key=lambda h: -h["pct"])
            prim, alias = collect.keyword_sets(name)
            watch = [h["name"] for h in hits]
            nh, nw = collect.match_news(news, prim, alias, watch, 3)
            item.update({
                "net_inflow": None, "inflow": None, "outflow": None, "members": None,
                "leader": "", "leader_pct": None, "intro": intro_by_cid.get(cid, ""),
                "limit_up_hits": hits[:6], "news_hits": nh, "news_weight": nw, "events": [],
                "keywords": kws, "top_stocks": [], "top_stocks_note": "补录日不提供成分股涨幅（现价非当日）",
            })
            item["reasons"] = build_caught_reasons(item, "概念")
            item["summary"] = caught_summary(item, "概念")
            hot_c.append(item)
            print(f"  [con] {name} {r['pct']:+.2f}% amt {r['amount']:.0f} lu {len(hits)} news {len(nh)}")

        for i, x in enumerate(hot_i, 1):
            x["rank"] = i
        for i, x in enumerate(hot_c, 1):
            x["rank"] = i

        # ---- rotation vs previous available day
        prev_src = None
        if prev_ds:
            prev_src = load_json(REPORTS / f"{prev_ds}.json") or load_json(HISTORY / f"{prev_ds}.json")
        rotation = {"has_prev": bool(prev_src), "prev_date": prev_ds if prev_src else "",
                    "prev_mode": (prev_src or {}).get("mode", "")}
        if prev_src:
            n1, c1, d1 = rotation_apply(hot_i, prev_src.get("hot_industry"), "行业")
            n2, c2, d2 = rotation_apply(hot_c, prev_src.get("hot_concept"), "概念")
            rotation.update({"new": n1 + n2, "continued": c1 + c2, "dropped": d1 + d2,
                             "new_industry": n1, "new_concept": n2,
                             "dropped_industry": d1, "dropped_concept": d2})
        else:
            for x in hot_i + hot_c:
                x["prev_rank"], x["rank_change"], x["status"] = None, None, "—"

        # ---- market stats
        max_board = ""
        for it in lu_items:
            m = re.match(r"(\d+)天(\d+)板", it.get("days") or "")
            val = int(m.group(1)) if m else (1 if it.get("days") == "首板" else 0)
            if not max_board or val > max_board[0]:
                max_board = (val, it.get("days") or "—")
        c_up, c_tot = count_up(pack["concepts"], d, exclude=collect.BLOCKLIST)
        i_up, i_tot = count_up(pack["industries"], d)
        market = {
            "limit_up": lu["total"],
            "limit_up_prev": int(prev_total or 0) or None,
            "open_num": open_count(ds),
            "max_board": max_board[1] if max_board else "—",
            "lianban": sum(1 for it in lu_items if re.search(r"天\d+板", it.get("days") or "")),
            "limit_up_stocks": lu_items,
            "concept_up": c_up, "concept_total": c_tot,
            "industry_up": i_up, "industry_total": i_tot,
        }

        indices = indices_for(ds)
        note = ("盘后补录：该交易日 16:00 任务未执行，事后补抓同花顺数据重建。"
                "板块涨跌幅与成交额来自同花顺板块/概念指数日K线，涨停池（含涨停原因、连板高度、炸板数）"
                "按历史日期回溯，7×24 快讯按时间回放；当日主力资金流（流入/流出/净流入）与概念事件未保留、无法回溯，"
                "故本日不含资金流指标，涨停归因与轮动结论仅供参考；个股概念归属取当前 F10 快照，历史口径略有偏差。")
        highlights = []
        if hot_i:
            highlights.append("行业主线：" + "、".join(
                f"{x['name']}（{x['pct']:+.2f}%，成交 {x['amount']:.0f} 亿）" for x in hot_i[:3])
                + f" 领涨；涨停 {lu['total']} 家" + (f"（较前日 {lu['total'] - prev_total:+d} 家）" if prev_total else "")
                + f"，最高板 {market['max_board']}。")
        if hot_c:
            highlights.append("概念热度：" + "、".join(f"{x['name']}（{x['pct']:+.2f}%）" for x in hot_c[:4]) + " 居前。")
        if indices:
            highlights.append("指数：" + "，".join(f"{i['name']} {i['pct']:+.2f}%" for i in indices) + "。")
        highlights.append("本日为盘后补录：板块涨幅与成交额为板块指数日K线口径，涨停与快讯为历史回溯，不含当日主力资金流。")
        report = {
            "date": ds, "mode": "full", "session": "盘后补录", "caught_up": True,
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source": "同花顺", "indices": indices, "market": market,
            "hot_industry": hot_i, "hot_concept": hot_c, "rotation": rotation,
            "note": note,
            "brief": {
                "headline": (f"盘后补录：{hot_i[0]['name']}领涨，涨停 {lu['total']} 家" if hot_i
                             else f"盘后补录：涨停 {lu['total']} 家"),
                "highlights": highlights,
            },
        }
        save_json(REPORTS / f"{ds}.json", report)
        old_hist = HISTORY / f"{ds}.json"
        if old_hist.exists():
            old_hist.unlink()
        (DATA / "daily").mkdir(exist_ok=True)
        (DATA / "daily" / f"{ds}.md").write_text(md_caught(report), encoding="utf-8")
        print(f"[catchup] saved report {ds}")

    collect.refresh_dates_index()
    print("[catchup] filled:", ",".join(missing_ds))


if __name__ == "__main__":
    main()
