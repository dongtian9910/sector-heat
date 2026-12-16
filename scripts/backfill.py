# -*- coding: utf-8 -*-
"""One-off / periodic backfill:
- concept universe (cid -> index code 885xxx + definition)
- 同花顺 kline for all industries & concepts (last ~15 trading days)
- market-only history snapshots for dates before the latest full report
- data/kline_pack.json used by the web dashboard heatmaps
Usage: python scripts/backfill.py [--universe-only]
"""
import re
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (DATA, HISTORY, RAW, REPORTS, clamp, http_get, jsonp, load_json,  # noqa: E402
                    pmap, save_json, strip_tags, trade_bars)
import collect  # noqa: E402

UNIVERSE_PATH = DATA / "concept_universe.json"
KLINE_PACK = DATA / "kline_pack.json"


def fetch_universe_codes():
    """Fetch every concept detail page once to map cid -> index code (885xxx) and definition."""
    universe = load_json(UNIVERSE_PATH, {}) or {}
    dates = sorted(REPORTS.glob("*.json"))
    if not dates:
        print("no report yet; run collect.py first")
        return universe
    latest = load_json(dates[-1])
    date = latest["date"]
    raw = load_json(RAW / date / "concept_flow.json", []) or []
    todo = [(c["cid"], c["name"]) for c in raw if c["cid"] and not (universe.get(c["cid"]) or {}).get("code")]
    print(f"[universe] total {len(raw)}, need fetch {len(todo)}")

    def one(pair):
        cid, name = pair
        for attempt in range(3):
            try:
                h = http_get(f"https://q.10jqka.com.cn/gn/detail/code/{cid}/",
                             ref="https://q.10jqka.com.cn/gn/", tries=2, timeout=12)
                cm = re.search(r"<h3>.*?<span>(\d{6})</span>", h, re.S)
                im = re.search(r"<h4>定义</h4>\s*<p[^>]*>(.*?)</p>", h, re.S)
                intro = strip_tags(im.group(1)) if im else ""
                if cm:
                    return cid, {"code": cm.group(1), "name": name, "intro": intro[:260]}
            except Exception:
                time.sleep(1.2 + attempt)
        return cid, None

    got = 0
    for i in range(0, len(todo), 40):
        chunk = todo[i:i + 40]
        res = pmap(one, chunk, workers=7)
        for cid, v in res:
            if v:
                universe[cid] = v
                got += 1
        save_json(UNIVERSE_PATH, universe)
        print(f"  batch {i // 40 + 1}: +{got} (universe {len(universe)})")
    # keep names fresh
    for c in raw:
        if c["cid"] in universe:
            universe[c["cid"]]["name"] = c["name"]
    save_json(UNIVERSE_PATH, universe)
    return universe


def kline_last(code, n=14, retries=4):
    url = f"https://d.10jqka.com.cn/v6/line/48_{code}/01/last{n}.js"
    for i in range(retries):
        try:
            txt = http_get(url, ref="https://q.10jqka.com.cn/", tries=2, timeout=12)
            d = jsonp(txt)
            bars = []
            for seg in (d.get("data") or "").split(";"):
                p = seg.split(",")
                if len(p) >= 7:
                    bars.append((p[0], float(p[4] or 0), float(p[6] or 0)))
            if bars:
                return code, bars
        except Exception:
            pass
        time.sleep(0.8 * (i + 1))
    return code, []


def fetch_kline_cached(codes, cache_path, n=14, force=False, fresh_until=None):
    cache = load_json(cache_path, {}) or {}
    if force and fresh_until:
        todo = [c for c in codes if not cache.get(c) or cache[c][-1][0] < fresh_until]
    elif force:
        todo = list(codes)
    else:
        todo = [c for c in codes if c not in cache or not cache[c]]
    print(f"[kline] cache {len(cache)}, need fetch {len(todo)}")
    for i in range(0, len(todo), 20):
        chunk = todo[i:i + 20]
        for code, bars in pmap(lambda c: kline_last(c, n), chunk, workers=4):
            if bars:
                cache[code] = bars
        save_json(cache_path, cache)
        print(f"  kline batch {i // 20 + 1}: cache {len(cache)}/{len(codes)}")
    return cache


def build_kline_pack(universe, n=14, force=False, fresh_until=None):
    # industry codes from latest raw industry snapshot
    dates = sorted(REPORTS.glob("*.json"))
    latest = load_json(dates[-1])
    ind_raw = load_json(RAW / latest["date"] / "industry.json", []) or []
    ind_map = {r["code"]: r["name"] for r in ind_raw if r.get("code")}

    cache_ind = fetch_kline_cached([k[0] for k in ind_map.items()], DATA / "kline_cache_industry.json",
                                   n=n, force=force, fresh_until=fresh_until)
    con_codes = [universe[cid]["code"] for cid in universe if universe[cid].get("code")]
    cache_con = fetch_kline_cached(con_codes, DATA / "kline_cache_concept.json", n=n, force=force,
                                   fresh_until=fresh_until)
    res_ind = [(code, cache_ind.get(code, [])) for code in ind_map]
    res_con = [(code, cache_con.get(code, [])) for code in con_codes]

    all_dates = sorted({b[0] for _, bars in res_ind for b in bars})
    # keep last 12 trading dates
    all_dates = all_dates[-12:]
    idx = {d: i for i, d in enumerate(all_dates)}

    def pack(bars_by_code, name_map):
        out = {}
        for code, bars in bars_by_code:
            if len(bars) < 2:
                continue
            by_date = {d: (c, a) for d, c, a in bars}
            prev_close = None
            pct, amt = {}, {}
            prev_d = None
            for d, c, a in bars:
                if prev_close:
                    pct[d] = round((c / prev_close - 1) * 100, 2)
                if d in idx:
                    amt[d] = round(a / 1e8, 2)
                prev_close = c
            out[code] = {"name": name_map.get(code, ""), "pct": pct, "amount": amt}
        return out

    pack_ind = pack(res_ind, ind_map)
    con_map = {universe[cid]["code"]: universe[cid]["name"] for cid in universe if universe[cid].get("code")}
    pack_con = pack(res_con, con_map)
    return {"dates": all_dates, "industries": pack_ind, "concepts": pack_con}


def hist_rank(pack, dates, total_cap, top_n=6, exclude=None):
    """Return {date: [top sectors by pct+amount score]}."""
    out = {}
    exclude = exclude or set()
    for d in dates:
        rows = []
        for code, v in pack.items():
            nm = v.get("name") or ""
            if nm in exclude or "ST" in nm.upper():
                continue
            pct = (v.get("pct") or {}).get(d)
            if pct is None or pct <= 0:
                continue
            amt = (v.get("amount") or {}).get(d, 0) or 0
            score = clamp(pct / 4.0) * 60 + clamp(amt / total_cap) * 40
            rows.append({"code": code, "name": v["name"], "pct": pct, "amount": amt,
                         "score": round(score, 1)})
        rows.sort(key=lambda x: (-x["score"], -x["pct"]))
        out[d] = rows[:top_n]
    return out


def main():
    only_universe = "--universe-only" in sys.argv
    t0 = time.time()
    universe = fetch_universe_codes()
    print(f"[universe] {len(universe)} concepts mapped in {time.time() - t0:.0f}s")
    if only_universe:
        return

    pack = build_kline_pack(universe)
    save_json(KLINE_PACK, pack)
    dates = pack["dates"]
    print(f"[kline] {len(dates)} dates {dates[0]}..{dates[-1]}, industries {len(pack['industries'])}, concepts {len(pack['concepts'])}")

    def hd(d):
        return f"{d[:4]}-{d[4:6]}-{d[6:]}"

    # full report dates (do not overwrite)
    full_dates = {p.stem for p in REPORTS.glob("*.json")}
    latest_full = max(full_dates) if full_dates else ""

    ind_hist = hist_rank(pack["industries"], [d for d in dates if hd(d) not in full_dates], 600)
    con_hist = hist_rank(pack["concepts"], [d for d in dates if hd(d) not in full_dates], 300,
                         exclude=collect.BLOCKLIST)

    # index history
    idx_pack = {}
    for code, name, path in [("000001", "上证指数", "sh_1A0001"), ("399001", "深证成指", "sz_399001"),
                             ("399006", "创业板指", "sz_399006"), ("000688", "科创50", "sh_1B0688")]:
        try:
            bars = trade_bars(path, 16)["bars"]
            bars = [b for b in bars if b["date"] in dates]
            idx_pack[code] = {"name": name, "bars": bars}
        except Exception as e:  # noqa
            print("idx fail", name, e)

    def indices_for(d):
        out = []
        for code, v in idx_pack.items():
            bars = v["bars"]
            pos = next((i for i, b in enumerate(bars) if b["date"] == d), None)
            if pos is None or pos == 0:
                continue
            last, prev = bars[pos], bars[pos - 1]
            out.append({"code": code, "name": v["name"], "price": round(last["close"], 2),
                        "pct": round((last["close"] / prev["close"] - 1) * 100, 2),
                        "amount": round(last["amount"] / 1e8, 1)})
        return out

    for d in dates:
        date = hd(d)
        if date in full_dates:
            continue
        hi, hc = ind_hist.get(d, []), con_hist.get(d, [])
        for i, x in enumerate(hi, 1):
            x["rank"] = i
            x["type"] = "行业"
        for i, x in enumerate(hc, 1):
            x["rank"] = i
            x["type"] = "概念"
        # limit-up pool backfill (同花顺涨停池支持历史日期)
        limit_up, prev_lu, lu_items, max_board = 0, 0, [], "—"
        try:
            lu = collect.fetch_limit_up(date)
            lu_items = lu["items"]
            limit_up = lu["total"]
            for it in lu_items:
                m = re.match(r"(\d+)天(\d+)板", it.get("days") or "")
                val = int(m.group(1)) if m else (1 if it.get("days") == "首板" else 0)
                if max_board == "—" or val > max_board[0]:
                    max_board = (val, it.get("days") or "—")
            # prev day count via index position
            pos = dates.index(d)
            if pos > 0:
                prev_lu = collect.fetch_limit_up(hd(dates[pos - 1]), limit=1, full=False).get("total", 50)
        except Exception as e:  # noqa
            print("lu backfill fail", date, e)
        if isinstance(max_board, tuple):
            max_board = max_board[1]

        # attach simple keyword limit-up hits to historical hot sectors
        for x in hi + hc:
            kws = [k for k in collect.keywords_for(x["name"]) if len(k) >= 2]
            hits = []
            for it in lu_items:
                r = it.get("reason") or ""
                if any(collect.kw_match(k, r) for k in kws):
                    hits.append({"code": it["code"], "name": it["name"], "reason": r,
                                 "days": it["days"], "pct": round(it["pct"], 2),
                                 "is_leader": it["name"] == x.get("leader")})
            hits.sort(key=lambda h: -h["pct"])
            x["limit_up_hits"] = hits[:5]
            x["leader"] = ""
            x["net_inflow"] = None

        rep = {
            "date": date, "mode": "market", "session": "行情回测",
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source": "同花顺", "indices": indices_for(d),
            "market": {"limit_up": limit_up, "limit_up_prev": prev_lu or None,
                       "open_num": None, "max_board": max_board,
                       "lianban": sum(1 for it in lu_items if re.search(r"天\d+板", it.get("days") or "")) if lu_items else 0,
                       "limit_up_stocks": lu_items, "concept_up": None, "concept_total": None,
                       "industry_up": None, "industry_total": len(pack["industries"])},
            "hot_industry": hi, "hot_concept": hc,
            "rotation": {"has_prev": False, "prev_date": "", "prev_mode": ""},
            "note": "历史回测：基于同花顺板块指数K线（涨跌幅+成交额）与当日涨停池排序，不含当日快讯/资金流数据。",
        }
        save_json(HISTORY / f"{date}.json", rep)
    collect.refresh_dates_index()
    print("[backfill] done in %.0fs; dates: %s" % (time.time() - t0, ", ".join(hd(d) for d in dates)))


if __name__ == "__main__":
    main()
