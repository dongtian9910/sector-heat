# -*- coding: utf-8 -*-
"""Rebuild the 2026-12-15 full report from the surviving pre-market 同花顺 snapshot
(raw/2026-12-15/analysis.json + concept.json) plus recovered 7x24 news, F10 concept
mapping and kline amounts. Used once after a 09:20 auction-window overwrite."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (DATA, HISTORY, RAW, REPORTS, clamp, http_json, load_json, save_json,  # noqa: E402
                    ts_to_str)
import collect  # noqa: E402

DATE = "2026-12-15"


def recover_news():
    start = 1797264000  # 2026-12-15 00:00:00 +08:00 computed below instead
    from datetime import datetime
    start = int(datetime(2026, 12, 15, 0, 0).timestamp())
    end = int(datetime(2026, 12, 16, 9, 15).timestamp())
    seen, out = set(), []
    for p in range(1, 14):
        try:
            d = http_json(f"https://news.10jqka.com.cn/tapp/news/push/stock/?page={p}&tag=&track=website&pagesize=100",
                          ref="https://news.10jqka.com.cn/")
            lst = ((d or {}).get("data") or {}).get("list") or []
        except Exception as e:  # noqa
            print("news page fail", p, e)
            break
        if not lst:
            break
        oldest = 0
        for x in lst:
            ts = int(x.get("ctime") or 0)
            oldest = min(oldest or ts, ts)
            nid = str(x.get("id", ""))
            if nid in seen or ts < start or ts > end:
                continue
            seen.add(nid)
            out.append({
                "id": nid, "title": (x.get("title") or "").strip(),
                "digest": " ".join((x.get("digest") or "").split()),
                "url": x.get("url") or "", "ctime": ts, "time": ts_to_str(ts),
                "tags": x.get("tags") or [], "stocks": x.get("stocks") or [],
            })
        print("news page", p, len(lst), ts_to_str(oldest))
        if oldest < start:
            break
    out.sort(key=lambda x: -x["ctime"])
    return out


def main():
    a = load_json(RAW / DATE / "analysis.json")
    concept_raw = load_json(RAW / DATE / "concept.json") or []
    events = load_json(RAW / DATE / "events.json", []) or []
    stock_concepts = load_json(RAW / DATE / "stock_concepts.json", {}) or {}
    universe = load_json(DATA / "concept_universe.json", {}) or {}
    pack = load_json(DATA / "kline_pack.json", {}) or {}
    lu_raw = load_json(RAW / DATE / "limit_up.json", {}) or {}
    lu_items_raw = lu_raw.get("items") or []

    news = recover_news()
    print("recovered news", len(news))
    save_json(RAW / DATE / "news.json", news)

    # clid -> cid / name
    clid_to_cid = {v["code"]: cid for cid, v in universe.items() if v.get("code")}
    code_to_uni = {v["code"]: (cid, v) for cid, v in universe.items() if v.get("code")}
    raw_by_code = {c["code"]: c for c in concept_raw}

    # market snapshot limit-up stocks (normalise)
    lu_market = []
    for it in (a.get("market") or {}).get("limit_up_stocks") or []:
        code = str(it.get("code", ""))
        extra = next((x for x in lu_items_raw if str(x.get("code")) == code), {})
        lu_market.append({
            "code": code, "name": it.get("name", ""), "reason": it.get("reason", ""),
            "days": it.get("days", ""), "pct": float(it.get("pct") or extra.get("pct") or 0),
            "price": extra.get("price", 0), "first_time": extra.get("first_time", ""),
            "open_num": extra.get("open_num", 0),
        })
    print("limit-up stocks", len(lu_market))

    # ---------------- industries ----------------
    hot_i = []
    for it in a.get("hot_industry") or []:
        c = dict(it)
        c["type"] = "行业"
        prim, alias = collect.keyword_sets(c["name"])
        watch = [c.get("leader")] + [h["name"] for h in (c.get("limit_up_hits") or [])]
        nh, nw = collect.match_news(news, prim, alias, watch, 3, alias_strong=True)
        c["news_hits"], c["news_weight"] = nh, nw
        c["events"] = collect.match_events(events, c["name"], collect.keywords_for(c["name"]))
        c["score"] = collect.score_industry(c)
        c.setdefault("top_stocks", [])
        c.setdefault("intro", "")
        hot_i.append(c)
    hot_i.sort(key=lambda x: (-x["score"], -x["pct"]))
    for i, c in enumerate(hot_i, 1):
        c["rank"] = i
        c["reasons"] = collect.build_reasons(c, "行业")
        c["summary"] = collect.summary_text(c, "行业")

    # ---------------- concepts ----------------
    hot_c = []
    for it in a.get("hot_concept") or []:
        c = dict(it)
        c["type"] = "概念"
        code = c.get("code", "")
        rc = raw_by_code.get(code, {})
        cid = c.get("cid") or rc.get("cid") or ""
        c["cid"] = cid
        uni = universe.get(cid) or {}
        c["intro"] = uni.get("intro", "")
        # kline amount for the day
        try:
            amt = (pack.get("concepts", {}).get(code, {}).get("amount") or {}).get("20261215")
            c["amount"] = amt if amt is not None else (c.get("inflow", 0) + c.get("outflow", 0) if c.get("inflow") is not None else None)
        except Exception:
            c["amount"] = None
        c["inflow"] = c.get("inflow") if c.get("inflow") is not None else None
        c["outflow"] = c.get("outflow") if c.get("outflow") is not None else None
        c["up_count"] = rc.get("zfl", c.get("up_count", 0))
        # limit-up hits: existing keyword hits + exact F10 concept mapping
        hits, seen_codes = [], set()
        for h in c.get("limit_up_hits") or []:
            if h["code"] not in seen_codes:
                seen_codes.add(h["code"])
                hits.append(h)
        for s in lu_market:
            if s["code"] in seen_codes:
                continue
            match = False
            for sc in stock_concepts.get(s["code"], []) or []:
                if clid_to_cid.get(sc.get("code")) == cid or sc.get("name") == c["name"]:
                    match = True
                    break
            if match:
                seen_codes.add(s["code"])
                hits.append({"code": s["code"], "name": s["name"], "reason": s["reason"],
                             "days": s["days"], "pct": s["pct"], "is_leader": s["name"] == c.get("leader"),
                             "first_time": s.get("first_time", "")})
        hits.sort(key=lambda h: (-h.get("is_leader", False), -h.get("pct", 0)))
        c["limit_up_hits"] = hits
        prim, alias = collect.keyword_sets(c["name"])
        watch = [h["name"] for h in hits]
        if code in pack.get("concepts", {}):
            pass
        nh, nw = collect.match_news(news, prim, alias, watch, 3)
        c["news_hits"], c["news_weight"] = nh, nw
        c["events"] = collect.match_events(events, c["name"], collect.keywords_for(c["name"]))
        # score with restored-day formula (member count unavailable)
        pct_s = clamp(c["pct"] / 3.5) * 26
        flow_s = clamp(c["net_inflow"] / 20.0) * 26
        amt_s = clamp((c.get("amount") or 0) / 400.0) * 12
        lu_s = clamp(len(hits) / 4.0) * 22
        nw_map = {3: 9.0, 2: 4.0, 1: 2.0}
        c["score"] = round(pct_s + flow_s + amt_s + lu_s + nw_map.get(nw, 0.0) + (5 if c["events"] else 0), 1)
        c["top_stocks"] = []
        c["leader"] = c.get("leader", "")
        hot_c.append(c)
    hot_c.sort(key=lambda x: (-x["score"], -x["pct"]))
    for i, c in enumerate(hot_c, 1):
        c["rank"] = i
        c["reasons"] = collect.build_reasons(c, "概念")
        c["summary"] = collect.summary_text(c, "概念")

    # ---------------- market / rotation / brief ----------------
    m = dict(a.get("market") or {})
    max_board, lian = "—", 0
    for s in lu_market:
        d = s.get("days") or ""
        mm = __import__("re").match(r"(\d+)天(\d+)板", d)
        if mm:
            lian += 1
            if max_board == "—" or int(mm.group(1)) > max_board[0]:
                max_board = (int(mm.group(1)), d)
        elif d == "首板" and max_board == "—":
            pass
    market = {
        "limit_up": m.get("limit_up", len(lu_market)), "limit_up_prev": m.get("limit_up_prev", 50),
        "open_num": m.get("open_num", 28), "max_board": max_board[1] if isinstance(max_board, tuple) else "—",
        "lianban": lian, "concept_up": m.get("concept_up"), "concept_total": m.get("concept_total"),
        "industry_up": m.get("industry_up"), "industry_total": m.get("industry_total"),
        "limit_up_stocks": lu_market,
    }
    prev_report = load_json(REPORTS / "2026-12-14.json")
    prev_src = prev_report or load_json(HISTORY / "2026-12-14.json")
    rotation = {"has_prev": bool(prev_src), "prev_date": "2026-12-14" if prev_src else "",
                "prev_mode": (prev_src or {}).get("mode", "")}

    def apply_rotation(hot, prev_list, kind_label):
        prev_map = {x["name"]: x.get("rank", i + 1) for i, x in enumerate(prev_list or [])}
        new, continued = [], []
        for c in hot:
            pr = prev_map.get(c["name"])
            c["prev_rank"] = pr
            c["rank_change"] = (pr - c["rank"]) if pr else None
            c["status"] = "延续" if pr else "新晋"
            (continued if pr else new).append({"name": c["name"], "type": c["type"], "rank": c["rank"],
                                               "prev_rank": pr, "pct": c["pct"]})
        cur = {c["name"] for c in hot}
        dropped = [{"name": n, "type": kind_label, "prev_rank": r} for n, r in prev_map.items() if n not in cur]
        dropped.sort(key=lambda x: x["prev_rank"] or 99)
        return new, continued, dropped

    if prev_src:
        n1, c1, d1 = apply_rotation(hot_i, prev_src.get("hot_industry"), "行业")
        n2, c2, d2 = apply_rotation(hot_c, prev_src.get("hot_concept"), "概念")
        rotation.update({"new": n1 + n2, "continued": c1 + c2, "dropped": d1 + d2})
    else:
        for c in hot_i + hot_c:
            c["prev_rank"], c["rank_change"], c["status"] = None, None, "—"

    report = {
        "date": DATE, "mode": "full", "session": "收盘复盘",
        "generated_at": "2026-12-16 08:57:22", "source": "同花顺",
        "indices": a.get("indices") or [], "market": market,
        "hot_industry": hot_i, "hot_concept": hot_c, "rotation": rotation,
    }
    report["brief"] = collect.build_brief(report, prev_src)
    save_json(REPORTS / f"{DATE}.json", report)
    (DATA / "daily").mkdir(exist_ok=True)
    (DATA / "daily" / f"{DATE}.md").write_text(collect.md_brief(report), encoding="utf-8")
    collect.refresh_dates_index()
    print("restored ->", REPORTS / f"{DATE}.json")
    print(" industry:", " | ".join(f"{x['rank']}.{x['name']} {x['score']} (lu{len(x['limit_up_hits'])},n{len(x['news_hits'])})" for x in hot_i))
    print(" concept :", " | ".join(f"{x['rank']}.{x['name']} {x['score']} (lu{len(x['limit_up_hits'])},n{len(x['news_hits'])})" for x in hot_c))
    print(" brief:", report["brief"]["headline"])


if __name__ == "__main__":
    main()
