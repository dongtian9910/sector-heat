# -*- coding: utf-8 -*-
"""Daily collector: 同花顺 hot sector rotation + why each sector is hot.

Usage: python scripts/collect.py
Writes:
  raw/<date>/*.json          raw snapshots
  data/reports/<date>.json   full analysed report
  data/daily/<date>.md       push-ready briefing
  data/dates.json            available dates index
"""
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (DATA, HISTORY, RAW, REPORTS, ROOT, clamp, http_get, http_json,  # noqa: E402
                    iso_to_hhmm, jsonp, load_json, num, pmap, save_json, strip_tags,
                    trade_bars, ts_to_str)

NOW = datetime.now()

INDEX_DEFS = [
    ("000001", "上证指数", "sh_1A0001"),
    ("399001", "深证成指", "sz_399001"),
    ("399006", "创业板指", "sz_399006"),
    ("000688", "科创50", "sh_1B0688"),
]

# 非主题类板块，避免霸占“热门概念”榜
BLOCKLIST = {
    "ST板块", "融资融券", "转融券标的", "沪股通", "深股通", "MSCI概念", "标普道琼斯A股",
    "富时罗素概念", "富时罗素概念股", "证金持股", "送转填权", "高送转", "预盈预增",
    "同花顺漂亮100", "同花顺出海50", "同花顺中特估100", "新股与次新股", "注册制次新股",
    "科创次新股", "高校概念", "参股新三板", "创投", "参股银行", "参股保险", "参股券商",
    "参股期货", "参股基金", "深圳国企改革", "上海国企改革", "央企国企改革", "国企改革",
    "地方国企改革", "中字头股票", "破净股", "低市盈率", "高股息精选", "年报预增", "中报预增",
    "一季报预增", "三季报预增", "摘帽", "举牌", "股权转让(并购重组)", "股权转让", "并购重组",
}

ALIASES = {
    "中芯国际概念": ["中芯国际", "晶圆代工", "国产芯片", "芯片代工", "半导体"],
    "国家大基金持股": ["大基金", "国家集成电路产业投资基金", "集成电路产业投资基金", "半导体"],
    "第三代半导体": ["碳化硅", "氮化镓", "SiC", "GaN"],
    "光刻机": ["光刻机", "光刻胶", "EUV", "DUV", "阿斯麦"],
    "光刻胶": ["光刻胶", "光刻机", "EUV"],
    "汽车芯片": ["车规芯片", "汽车芯片", "车规级", "MCU"],
    "存储芯片": ["存储芯片", "闪存", "DRAM", "NAND", "HBM", "存储"],
    "先进封装": ["先进封装", "Chiplet", "CoWoS", "封装"],
    "减速器": ["减速器", "谐波减速器", "RV减速器"],
    "人形机器人": ["人形机器人", "机器人", "具身智能", "灵巧手"],
    "机器人概念": ["机器人", "人形机器人", "具身智能"],
    "固态电池": ["固态电池", "半固态电池", "硫化物"],
    "汽车热管理": ["热管理", "液冷", "热泵"],
    "无线耳机": ["无线耳机", "TWS", "耳机"],
    "苹果概念": ["苹果", "iPhone", "果链"],
    "富士康概念": ["富士康", "工业富联"],
    "AI PC": ["AI PC", "AIPC", "AI笔记本"],
    "AI应用": ["AI应用", "AI Agent", "智能体"],
    "AI智能体": ["AI智能体", "智能体", "Agent"],
    "DeepSeek概念": ["DeepSeek", "深度求索"],
    "算力租赁": ["算力租赁", "算力"],
    "东数西算(算力)": ["东数西算", "算力"],
    "液冷服务器": ["液冷", "液冷服务器"],
    "共封装光学(CPO)": ["CPO", "共封装光学", "光模块"],
    "铜缆高速连接": ["铜缆高速连接", "高速铜缆", "铜连接"],
    "工业母机": ["工业母机", "机床", "数控机床"],
    "PEEK材料": ["PEEK", "聚醚醚酮"],
    "一体化压铸": ["一体化压铸", "压铸"],
    "光伏概念": ["光伏", "硅料", "硅片", "组件"],
    "钙钛矿电池": ["钙钛矿"],
    "可控核聚变": ["可控核聚变", "核聚变", "聚变"],
    "商业航天": ["商业航天", "卫星互联网", "火箭"],
    "低空经济": ["低空经济", "eVTOL", "无人机"],
    "创新药": ["创新药", "ADC", "license-out", "BD"],
    "CRO概念": ["CRO", "CXO", "医药外包"],
    "黄金概念": ["黄金", "金价"],
    "稀土永磁": ["稀土", "永磁", "镨钕"],
    "小金属概念": ["小金属", "钨", "锑", "钼"],
    "半导体": ["半导体", "芯片", "晶圆", "集成电路"],
    "电池": ["电池", "锂电", "固态电池"],
    "燃气": ["燃气", "天然气", "LNG"],
    "电力": ["电力", "电价", "电网"],
    "电机": ["电机", "机器人电机"],
    "元件": ["元件", "PCB", "被动元件", "电容", "MLCC"],
    "电子化学品": ["电子化学品", "电子特气", "湿电子化学品", "光刻胶"],
    "通用设备": ["通用设备", "机械设备", "机床"],
    "自动化设备": ["自动化设备", "自动化", "机器人", "工控"],
    "汽车零部件": ["汽车零部件", "汽配", "零部件"],
    "塑料制品": ["塑料", "改性塑料", "PEEK"],
    "军工": ["军工", "国防军工"],
    "消费电子": ["消费电子", "果链", "手机"],
}

SHORT_ASCII = re.compile(r"[A-Za-z0-9]{1,3}")


def parse_kv_table(tbody, min_cols):
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tbody, re.S):
        tds = [strip_tags(x) for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if len(tds) >= min_cols:
            rows.append((tds, tr))
    return rows


# --------------------------------------------------------------------------- fetchers
def _concept_rows_from_pages(page_url, max_pages=12):
    rows_out = []
    for p in range(1, max_pages + 1):
        url = page_url.format(p=p)
        try:
            h = http_get(url, ref="https://data.10jqka.com.cn/funds/gnzjl/", tries=2)
        except Exception as e:  # noqa
            print(f"[concept] page {p} fetch error: {str(e)[:100]}")
            break
        tb = re.search(r"<tbody>(.*?)</tbody>", h, re.S)
        if not tb:
            title = re.search(r"<title>(.*?)</title>", h, re.S)
            snippet = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h))[:120]
            print(f"[concept] page {p} no tbody: len={len(h)} title={(title.group(1).strip() if title else '')[:30]} "
                  f"head={snippet}")
            break
        rows = parse_kv_table(tb.group(1), 11)
        if not rows:
            print(f"[concept] page {p} empty table")
            break
        rows_out.extend(rows)
        if len(rows) < 50:
            break
    return rows_out


def _concept_rows_from_gnpage():
    """兜底：q.10jqka.com.cn/gn/ 页面内嵌 gnSection（含 涨跌幅/主力净流入），无 流入流出/成分数/领涨股。"""
    try:
        h = http_get("https://q.10jqka.com.cn/gn/", ref="https://q.10jqka.com.cn/", tries=3)
        a = h.find("value='", h.find('id="gnSection"'))
        if a < 0:
            print("[concept] gnSection not found")
            return []
        a += len("value='")
        b = h.find("'", a)
        data = json.loads(h[a:b])
        out = []
        for key, v in data.items():
            cid = str(v.get("cid") or key or "").split("_")[-1]
            if not cid.isdigit():
                cid = str(v.get("cid") or key or "")
            out.append({
                "cid": cid,
                "name": (v.get("platename") or "").strip(),
                "index_value": 0.0,
                "pct": num(v.get("199112")),
                "inflow": None,
                "outflow": None,
                "net_inflow": num(v.get("zjjlr")),
                "members": 0,
                "leader": "",
                "leader_pct": 0.0,
                "leader_price": 0.0,
                "leader_code": "",
            })
        print(f"[concept] gnSection fallback rows {len(out)}")
        return out
    except Exception as e:  # noqa
        print(f"[concept] gnSection fallback error: {str(e)[:120]}")
        return []


def fetch_concept_flow():
    out = []
    rows = _concept_rows_from_pages("https://data.10jqka.com.cn/funds/gnzjl/page/{p}/")
    if len(rows) < 330:
        print(f"[concept] default ordering gave {len(rows)} rows, try code-order pagination")
        rows2 = _concept_rows_from_pages(
            "https://data.10jqka.com.cn/funds/gnzjl/field/code/order/desc/page/{p}/")
        if len(rows2) > len(rows):
            rows = rows2
    for tds, tr in rows:
        cid_m = re.search(r"/code/(\d+)/", tr)
        lc_m = re.search(r"stockpage\.10jqka\.com\.cn/(\d{6})", tr)
        out.append({
            "cid": cid_m.group(1) if lc_m and cid_m else (cid_m.group(1) if cid_m else ""),
            "name": tds[1].strip(),
            "index_value": num(tds[2]),
            "pct": num(tds[3]),
            "inflow": num(tds[4]),
            "outflow": num(tds[5]),
            "net_inflow": num(tds[6]),
            "members": int(num(tds[7])),
            "leader": tds[8].strip(),
            "leader_pct": num(tds[9]),
            "leader_price": num(tds[10]),
            "leader_code": lc_m.group(1) if lc_m else "",
        })
    seen = {}
    for r in out:
        if r["cid"] and r["cid"] not in seen:
            seen[r["cid"]] = r
    res = list(seen.values())
    if len(res) < 330:
        fb = _concept_rows_from_gnpage()
        if len(fb) > len(res):
            res = fb
    print(f"[concept] final rows {len(res)}")
    return res


def fetch_industries(target_compact):
    """行业资金流（data.10jqka，盘前/盘后均保留最近交易日数据）+ 同花顺行业指数K线成交额。"""
    out = []
    for p in range(1, 4):
        url = f"https://data.10jqka.com.cn/funds/hyzjl/page/{p}/"
        h = http_get(url, ref="https://data.10jqka.com.cn/funds/hyzjl/")
        tb = re.search(r"<tbody>(.*?)</tbody>", h, re.S)
        if not tb:
            break
        rows = parse_kv_table(tb.group(1), 11)
        for tds, tr in rows:
            cm = re.search(r"/thshy/detail/code/(\d{6})/", tr)
            lc = re.search(r"stockpage\.10jqka\.com\.cn/(\d{6})", tr)
            out.append({
                "code": cm.group(1) if cm else "",
                "name": tds[1].strip(),
                "pct": num(tds[3]),
                "net_inflow": num(tds[6]),
                "members": int(num(tds[7])),
                "leader": tds[8].strip(),
                "leader_pct": num(tds[9]),
                "leader_price": num(tds[10]),
                "leader_code": lc.group(1) if lc else "",
                "inflow": num(tds[4]),
                "outflow": num(tds[5]),
            })
        if len(rows) < 50:
            break
    seen = {}
    for r in out:
        if r["code"] and r["code"] not in seen:
            seen[r["code"]] = r
    rows = list(seen.values())

    def attach_amount(r):
        try:
            bars = trade_bars(f"48_{r['code']}", 6)["bars"]
            bar = next((b for b in reversed(bars) if b["date"] == target_compact), None)
            if bar and bar["amount"]:
                amt = bar["amount"] / 1e8
            else:
                amt = r.get("inflow", 0) + r.get("outflow", 0)
        except Exception:
            amt = r.get("inflow", 0) + r.get("outflow", 0)
        r["amount"] = round(amt, 2)
        r["volume"] = 0.0
        return r

    rows = pmap(attach_amount, rows, workers=10)

    # 可选：同花顺行业列表里带涨跌家数，能取到就补上
    try:
        h = http_get("https://q.10jqka.com.cn/thshy/", ref="https://q.10jqka.com.cn/thshy/", tries=2)
        tb = re.search(r"<tbody>(.*?)</tbody>", h, re.S)
        if tb:
            for tds, tr in parse_kv_table(tb.group(1), 12):
                nm = tds[1].strip()
                for r in rows:
                    if r["name"] == nm:
                        r["up"] = int(num(tds[6]))
                        r["down"] = int(num(tds[7]))
                        break
    except Exception:
        pass
    for r in rows:
        r.setdefault("up", None)
        r.setdefault("down", None)
        r.setdefault("avg_price", 0.0)
    return rows


def fetch_industries_old():
    out = []
    for p in range(1, 5):
        if p == 1:
            url = "https://q.10jqka.com.cn/thshy/"
        else:
            url = f"https://q.10jqka.com.cn/thshy/index/field/199112/order/desc/page/{p}/ajax/1/"
        h = http_get(url, ref="https://q.10jqka.com.cn/thshy/")
        tb = re.search(r"<tbody>(.*?)</tbody>", h, re.S)
        if not tb:
            break
        rows = parse_kv_table(tb.group(1), 12)
        for tds, tr in rows:
            cm = re.search(r"/code/(\d{6})/", tr)
            out.append({
                "code": cm.group(1) if cm else "",
                "name": tds[1].strip(),
                "pct": num(tds[2]),
                "volume": num(tds[3]),
                "amount": num(tds[4]),
                "net_inflow": num(tds[5]),
                "up": int(num(tds[6])),
                "down": int(num(tds[7])),
                "avg_price": num(tds[8]),
                "leader": tds[9].strip(),
                "leader_price": num(tds[10]),
                "leader_pct": num(tds[11]),
            })
        if len(rows) < 40:
            break
    seen = {}
    for r in out:
        if r["code"]:
            seen[r["code"]] = r
    return list(seen.values())


def fetch_limit_up(date_str, limit=200, full=True):
    ds = date_str.replace("-", "")
    items, total = [], 0
    p = 1
    while p <= 5:
        url = ("https://data.10jqka.com.cn/dataapi/limit_up/limit_up_pool?"
               f"page={p}&limit={limit}&field=199112,10,9001,330323,330324,330325,9002,330329,"
               "133971,133970,1968584,3475914,9003,9004&filter=HS,GEM2STAR"
               f"&order_field=330324&order_type=0&date={ds}")
        d = http_json(url, ref="https://data.10jqka.com.cn/datacenterph/limitup/limtupInfo.html")
        data = (d or {}).get("data") or {}
        total = int((data.get("page") or {}).get("total") or 0)
        batch = data.get("info") or []
        if not full:
            return {"total": total, "items": []}
        for x in batch:
            items.append({
                "code": str(x.get("code", "")),
                "name": x.get("name", ""),
                "reason": (x.get("reason_type") or "").strip(),
                "days": x.get("high_days") or ("首板" if not x.get("high_days_value") else ""),
                "pct": float(x.get("change_rate") or 0),
                "price": float(x.get("latest") or 0),
                "open_num": int(x.get("open_num") or 0),
                "limit_type": x.get("limit_up_type", ""),
                "order_amount": float(x.get("order_amount") or 0),
                "first_time": iso_to_hhmm(x.get("first_limit_up_time") or 0),
                "last_time": iso_to_hhmm(x.get("last_limit_up_time") or 0),
                "is_again": int(x.get("is_again_limit") or 0),
            })
        if len(items) >= total or not batch:
            break
        p += 1
    return {"total": total or len(items), "items": items}


def fetch_news(target_date):
    start = datetime.strptime(target_date, "%Y-%m-%d").timestamp()
    end = NOW.timestamp() + 60
    items, seen = [], set()
    for p in range(1, 4):
        url = ("https://news.10jqka.com.cn/tapp/news/push/stock/?"
               f"page={p}&tag=&track=website&pagesize=100")
        d = http_json(url, ref="https://news.10jqka.com.cn/")
        lst = ((d or {}).get("data") or {}).get("list") or []
        for x in lst:
            nid = str(x.get("id", ""))
            ts = int(x.get("ctime") or 0)
            if nid in seen or ts < start or ts > end:
                continue
            seen.add(nid)
            items.append({
                "id": nid,
                "title": (x.get("title") or "").strip(),
                "digest": re.sub(r"\s+", " ", (x.get("digest") or "")).strip(),
                "url": x.get("url") or "",
                "ctime": ts,
                "time": ts_to_str(ts),
                "tags": x.get("tags") or [],
                "stocks": [s for s in (x.get("stocks") or []) if isinstance(s, str)],
            })
        if not lst or len(items) >= 220:
            break
    return items


def fetch_events():
    h = http_get("https://q.10jqka.com.cn/gn/", ref="https://q.10jqka.com.cn/")
    tb = re.search(r"<tbody>(.*?)</tbody>", h, re.S)
    out = []
    if not tb:
        return out
    for tds, tr in parse_kv_table(tb.group(1), 5):
        links = re.findall(r'href="([^"]+)"', tr)
        url = next((u for u in links if "/gn/detail/" in u), "")
        ev_url = next((u for u in links if "/gn/detail/" not in u and u.startswith("http")), "")
        out.append({
            "date": tds[0],
            "name": tds[1],
            "event": tds[2],
            "url": url,
            "event_url": ev_url,
            "leader": tds[3],
            "members": int(num(tds[4])),
        })
    return out


def fetch_stock_concepts(code):
    try:
        h = http_get(f"https://basic.10jqka.com.cn/{code}/concept.html",
                     ref="https://basic.10jqka.com.cn/")
        pairs = re.findall(r'<td class="gnName"[^>]*clid="(\d+)"[^>]*>\s*([^<]+?)\s*</td>', h)
        if not pairs:
            pairs = re.findall(r'clid="(\d+)"[^>]*>\s*([^<]+?)\s*</td>', h)
        return code, [{"code": c, "name": n.strip()} for c, n in pairs]
    except Exception:
        return code, []


def parse_stock_rows(h, limit=8):
    tb = re.search(r"<tbody>(.*?)</tbody>", h, re.S)
    rows = []
    if not tb:
        return rows
    for tds, tr in parse_kv_table(tb.group(1), 10):
        if not re.fullmatch(r"\d{6}", tds[1].strip()):
            continue
        rows.append({
            "code": tds[1].strip(), "name": tds[2].strip(),
            "price": num(tds[3]), "pct": num(tds[4]),
            "amount": tds[10].strip() if len(tds) > 10 else "",
        })
        if len(rows) >= limit:
            break
    return rows


def fetch_concept_detail(cid, name):
    try:
        h = http_get(f"https://q.10jqka.com.cn/gn/detail/code/{cid}/",
                     ref="https://q.10jqka.com.cn/gn/")
        cm = re.search(r"<h3>.*?<span>(\d{6})</span>", h, re.S)
        intro = ""
        im = re.search(r"<h4>定义</h4>\s*<p[^>]*>(.*?)</p>", h, re.S)
        if im:
            intro = strip_tags(im.group(1))
        return {"cid": cid, "index_code": cm.group(1) if cm else "", "intro": intro,
                "stocks": parse_stock_rows(h, 8)}
    except Exception:
        return {"cid": cid, "index_code": "", "intro": "", "stocks": []}


def fetch_industry_detail(code, pages=10):
    """Return constituent codes + top stocks for an industry."""
    codes, stocks, total_pages = [], [], 1
    try:
        h = http_get(f"https://q.10jqka.com.cn/thshy/detail/code/{code}/",
                     ref="https://q.10jqka.com.cn/thshy/")
        m = re.search(r'page_info">\d+/(\d+)<', h)
        total_pages = int(m.group(1)) if m else 1
        tb = re.search(r"<tbody>(.*?)</tbody>", h, re.S)
        if tb:
            for tds, tr in parse_kv_table(tb.group(1), 10):
                cd = tds[1].strip()
                if re.fullmatch(r"\d{6}", cd):
                    codes.append(cd)
                    if len(stocks) < 8:
                        stocks.append({"code": cd, "name": tds[2].strip(),
                                       "price": num(tds[3]), "pct": num(tds[4]),
                                       "amount": tds[10].strip() if len(tds) > 10 else ""})
    except Exception:
        pass
    total_pages = min(total_pages, pages)
    if total_pages > 1:
        def one(p):
            try:
                h2 = http_get(f"https://q.10jqka.com.cn/thshy/detail/page/{p}/code/{code}/",
                              ref="https://q.10jqka.com.cn/thshy/")
                tb2 = re.search(r"<tbody>(.*?)</tbody>", h2, re.S)
                if not tb2:
                    return []
                return [tds[1].strip() for tds, _ in parse_kv_table(tb2.group(1), 10)
                        if re.fullmatch(r"\d{6}", tds[1].strip())]
            except Exception:
                return []
        for lst in pmap(one, range(2, total_pages + 1), workers=6):
            codes.extend(lst)
    return {"code": code, "constituents": sorted(set(codes)), "stocks": stocks,
            "pages": total_pages}


# ------------------------------------------------------------------ text/catalyst matching
def keyword_sets(name):
    """Return (primary, alias) keywords. Primary comes from the sector name; alias from theme synonyms."""
    primary, alias = [], []

    def add(lst, k):
        k = (k or "").strip()
        if len(k) >= 2 and k not in lst:
            lst.append(k)

    add(primary, name)
    base = re.sub(r"(概念|板块|指数)$", "", name).strip()
    add(primary, base)
    for part in re.split(r"[()+（）/、\s]+", name):
        add(primary, part)
        add(primary, re.sub(r"(概念|板块|指数)$", "", part))
    for src in (name, base):
        for a in ALIASES.get(src, []):
            add(alias, a)
    alias = [a for a in alias if a not in primary]
    return primary, alias


def keywords_for(name):
    p, a = keyword_sets(name)
    return p + a


def kw_match(kw, text):
    if not kw or not text:
        return False
    if SHORT_ASCII.fullmatch(kw):
        return re.search(rf"(?<![A-Za-z0-9]){re.escape(kw)}(?![A-Za-z0-9])", text, re.I) is not None
    return kw.lower() in text.lower()


AMBIG_DIGEST = {"苹果", "小米", "华为", "存储", "元件", "电机", "燃气", "塑料", "汽车", "金属"}


def _kw_in_digest(kw, text):
    if not kw or not text:
        return False
    if SHORT_ASCII.fullmatch(kw):
        return len(kw) >= 3 and re.search(rf"(?<![A-Za-z0-9]){re.escape(kw)}(?![A-Za-z0-9])",
                                           text, re.I) is not None
    return len(kw) >= 3 and kw not in AMBIG_DIGEST and kw.lower() in text.lower()


NEG_TITLE = re.compile(r"不从事|未开展|澄清|异动|风险提示|终止|减持|立案|处罚|问询|关注函|退市"
                       r"|A股(收评|午评|午盘|早盘|开盘|收盘)|^(收评|午评)|港股收评|美股收盘|盘前必读")


def match_news(news_list, primary, alias, watch_stocks, limit=3, alias_strong=False):
    strong, related, weak = [], [], []
    watch = set(s for s in watch_stocks if s)
    for n in news_list:
        title, digest = n["title"], n["digest"]
        why, w = [], 0
        for kw in primary:
            if kw_match(kw, title):
                w, why = 3, [kw]
                break
        if w < 3:
            for s in watch:
                if s in n["stocks"]:
                    w, why = 3, [s]
                    break
        if w < 3:
            for kw in alias:
                if kw_match(kw, title):
                    w, why = (3 if alias_strong else 2), [kw]
                    break
        if w == 3 and NEG_TITLE.search(title):
            w = 2
        if w == 0:
            for kw in primary:
                if _kw_in_digest(kw, digest):
                    w, why = 1, [kw]
                    break
        if w == 3:
            strong.append((n, why))
        elif w == 2:
            related.append((n, why))
        elif w == 1:
            weak.append((n, why))

    def mk(pair, w):
        n, why = pair
        return {"title": n["title"], "url": n["url"], "time": n["time"], "ctime": n["ctime"],
                "digest": n["digest"][:160], "weight": w, "match": why[:2]}

    for lst in (strong, related, weak):
        lst.sort(key=lambda x: -x[0]["ctime"])
    chosen = ([mk(x, 3) for x in strong[:2]] + [mk(x, 2) for x in related[:1]]
              + [mk(x, 1) for x in weak[:1]])
    out, seen_t = [], set()
    for h in chosen:
        key = h["title"][:12]
        if key in seen_t:
            continue
        seen_t.add(key)
        out.append(h)
    out = out[:limit]
    out.sort(key=lambda x: (-x["weight"], -x["ctime"]))
    nw = max([h["weight"] for h in out], default=0)
    return out, nw


def match_events(events, name, kws):
    out = []
    name_core = re.sub(r"(概念|板块|指数)$", "", name)
    for e in events:
        en = e["name"]
        en_core = re.sub(r"(概念|板块|指数)$", "", en)
        hit = False
        if en_core and (en_core == name_core or (len(en_core) >= 3 and (en_core in name or name_core in en_core))):
            hit = True
        if not hit:
            for kw in kws:
                if len(kw) >= 2 and (kw in en or kw in e["event"]):
                    hit = True
                    break
        if hit:
            out.append({"date": e["date"], "name": e["name"], "event": e["event"],
                        "event_url": e["event_url"]})
    return out[:2]


def build_reasons(sector, kind):
    name, pct = sector["name"], sector["pct"]
    lu = sector.get("limit_up_hits") or []
    news = sector.get("news_hits") or []
    events = sector.get("events") or []
    reasons = []
    # 1) 资金/量价
    if kind == "行业":
        up, down = sector.get("up"), sector.get("down")
        t = (f"板块涨 {pct:+.2f}%，成交额 {sector.get('amount', 0):.2f} 亿元，"
             f"主力净流入 {sector.get('net_inflow', 0):+.2f} 亿元")
        if up is not None and down is not None and (up + down) > 0:
            t += f"；上涨 {up} 家 / 下跌 {down} 家（上涨占比 {up / (up + down) * 100:.0f}%）。"
        elif sector.get("members"):
            t += f"；板块内 {sector.get('members')} 家公司。"
        else:
            t += "。"
    else:
        if sector.get("inflow") is not None and sector.get("outflow") is not None:
            t = (f"板块涨 {pct:+.2f}%，主力资金流入 {sector.get('inflow', 0):.2f} 亿元、"
                 f"流出 {sector.get('outflow', 0):.2f} 亿元，净流入 {sector.get('net_inflow', 0):+.2f} 亿元"
                 + (f"；板块内 {sector.get('members')} 家公司。" if sector.get("members") else "。"))
        else:
            t = (f"板块涨 {pct:+.2f}%，成交额 {sector.get('amount', 0):.2f} 亿元，"
                 f"主力净流入 {sector.get('net_inflow', 0):+.2f} 亿元。")
    reasons.append({"type": "资金", "text": t})
    # 2) 涨停催化
    if lu:
        parts = []
        for h in lu[:4]:
            seg = f"{h['name']}（{h.get('days', '')}"
            if h.get("is_leader"):
                seg += "，领涨股"
            seg += f"）：{h['reason']}" if h.get("reason") else ""
            parts.append(seg)
        reasons.append({"type": "涨停", "text": f"板块内 {len(lu)} 只涨停股给出直接催化 — " + "；".join(parts) + "。"})
    # 3) 消息
    strong_news = [n for n in news if n.get("weight", 0) >= 3]
    related_news = [n for n in news if n.get("weight", 0) == 2]
    weak_news = [n for n in news if n.get("weight", 0) == 1]
    if strong_news:
        parts = [f"《{n['title']}》" + (f"：{n['digest'][:70]}…" if n.get("digest") else "") for n in strong_news[:2]]
        reasons.append({"type": "消息", "text": "直接催化 — " + "；".join(parts)})
    elif related_news:
        n = related_news[0]
        reasons.append({"type": "消息", "text": f"产业链相关快讯（间接）—《{n['title']}》。"})
    elif weak_news:
        n = weak_news[0]
        reasons.append({"type": "消息", "text": f"相关研报/快讯提及 —《{n['title']}》。"})
    # 4) 驱动事件
    if events:
        e = events[0]
        reasons.append({"type": "事件", "text": f"{e['date']} 同花顺概念事件：{e['event']}。"})
    # 5) 解读 / 缺失说明
    leader = sector.get("leader")
    lead_txt = f"领涨股 {leader}（{sector.get('leader_pct', 0):+.2f}%）" if leader else "龙头股"
    n_lu = len(lu)
    if n_lu >= 2 and strong_news:
        reasons.append({"type": "解读", "text": (
            f"涨停梯队与消息面共振：{strong_news[0]['title']}，叠加板块内 {n_lu} 只涨停股，"
            "属于消息+资金共振的主线方向，重点看次日高标能否继续晋级。")})
    elif strong_news:
        extra = f"，板块内另有 {n_lu} 只涨停跟随" if n_lu == 1 else ""
        reasons.append({"type": "解读", "text": (
            f"消息驱动型：{strong_news[0]['title']}，{lead_txt}{extra}，"
            "属于事件催化下的板块进攻，持续性看后续催化能否接力。")})
    elif n_lu >= 2:
        reasons.append({"type": "解读", "text": (
            f"涨停驱动型：{lu[0]['name']}（{lu[0].get('days', '')}）带动题材扩散，催化为“{lu[0]['reason']}”；"
            f"板块内共 {n_lu} 只涨停，但消息面暂无新增强催化，持续性取决于龙头连板高度与首板晋级率。")})
    elif n_lu == 1:
        reasons.append({"type": "解读", "text": (
            f"局部涨停带动型：仅 {lu[0]['name']}（{lu[0].get('days', '')}，{lu[0]['reason']}）涨停，"
            f"{lead_txt}，扩散力度有限；同时无强快讯催化，更偏向资金推动的权重/龙头行情。")})
    else:
        reasons.append({"type": "解读", "text": (
            f"资金/权重驱动型：当日无直接涨停股或强快讯催化，{lead_txt}，"
            "板块主要靠大市值权重与龙头带动，短线爆发力弱于涨停驱动型，跟踪资金能否连续流入。")})
    return reasons


def summary_text(sector, kind):
    name, pct = sector["name"], sector["pct"]
    lu = sector.get("limit_up_hits") or []
    news = sector.get("news_hits") or []
    events = sector.get("events") or []
    parts = []
    if kind == "行业":
        parts.append(f"{name}涨 {pct:.2f}%，成交额 {sector.get('amount', 0):.2f} 亿元，"
                     f"主力净流入 {sector.get('net_inflow', 0):.2f} 亿元")
    else:
        if sector.get("inflow") is not None and sector.get("outflow") is not None:
            parts.append(f"{name}涨 {pct:.2f}%，主力资金流入 {sector.get('inflow', 0):.2f} 亿 / "
                         f"流出 {sector.get('outflow', 0):.2f} 亿，净流入 {sector.get('net_inflow', 0):.2f} 亿元")
        else:
            parts.append(f"{name}涨 {pct:.2f}%，成交额 {sector.get('amount', 0):.2f} 亿元，"
                         f"主力净流入 {sector.get('net_inflow', 0):.2f} 亿元")
    if sector.get("leader"):
        parts.append(f"领涨股{sector['leader']}（{sector.get('leader_pct', 0):+.2f}%）")
    head = "，".join(parts) + "。"
    tail = []
    if lu:
        tail.append("涨停催化：" + "、".join(f"{h['name']}（{h.get('reason', '')}）" for h in lu[:3]))
    if news and news[0].get("weight", 0) >= 3:
        tail.append("消息面：" + news[0]["title"])
    elif news and news[0].get("weight", 0) == 2:
        tail.append("产业链相关：" + news[0]["title"])
    if events:
        tail.append("事件：" + events[0]["event"][:50])
    if not tail:
        tail.append("无直接涨停/快讯催化，属资金与龙头带动的联动上涨")
    return head + " ".join(tail) + "。"


# ------------------------------------------------------------------ scoring
def score_concept(c):
    pct_s = clamp(c["pct"] / 3.5) * 26
    flow_s = clamp(c["net_inflow"] / 20.0) * 26
    amt = (c.get("inflow") or 0) + (c.get("outflow") or 0)
    amt_s = clamp(amt / 400.0) * 12
    mem = max(c.get("members", 0), 1)
    lu_ratio = len(c.get("limit_up_hits") or []) / mem
    lu_s = clamp(lu_ratio / 0.05) * 22
    nw = max([n["weight"] for n in (c.get("news_hits") or [])], default=0)
    news_s = {3: 9.0, 2: 4.0, 1: 2.0}.get(nw, 0.0)
    ev_s = 5 if c.get("events") else 0
    return round(pct_s + flow_s + amt_s + lu_s + news_s + ev_s, 1)


def score_industry(c):
    amt_s = clamp(c.get("amount", 0) / 800.0) * 28
    flow_s = clamp(c.get("net_inflow", 0) / 40.0) * 22
    pct_s = clamp(c.get("pct", 0) / 3.0) * 22
    lu_s = clamp(len(c.get("limit_up_hits") or []) / 4.0) * 20
    nw = max([n["weight"] for n in (c.get("news_hits") or [])], default=0)
    news_s = {3: 8.0, 2: 3.5, 1: 1.5}.get(nw, 0.0)
    return round(amt_s + flow_s + pct_s + lu_s + news_s, 1)


# ------------------------------------------------------------------ brief
def build_brief(report, prev):
    m = report["market"]
    hi, hc = report["hot_industry"], report["hot_concept"]
    idx = report["indices"]
    idx_txt = "，".join(f"{i['name']} {i['pct']:+.2f}%" for i in idx)
    hl = []
    if hi:
        top = hi[0]
        lu_txt = f"，涨停 {len(top['limit_up_hits'])} 家" if top.get("limit_up_hits") else ""
        hl.append(f"主线：{top['name']} 热度第 1（{top['pct']:+.2f}%，成交 {top['amount']:.0f} 亿，"
                  f"主力净流入 {top['net_inflow']:+.2f} 亿{lu_txt}）；紧跟其后的是"
                  + "、".join(f"{x['name']}（{x['pct']:+.2f}%）" for x in hi[1:3]) + "。")
    if hc:
        def tag(x):
            lu_n = len(x["limit_up_hits"])
            strong = any(n.get("weight", 0) >= 3 for n in x.get("news_hits") or [])
            if lu_n >= 2 and strong:
                return f"涨停 {lu_n} 家+消息催化"
            if lu_n >= 2:
                return f"涨停催化 {lu_n} 家"
            if strong:
                return "消息催化"
            if lu_n == 1:
                return "局部涨停"
            return "资金驱动"
        hl.append("概念端：" + "、".join(f"{x['name']}（{x['pct']:+.2f}%，{tag(x)}）" for x in hc[:4])
                  + f" 领跑，共 {m['concept_up']}/{m['concept_total']} 个概念收涨。")
    diff = m["limit_up"] - m.get("limit_up_prev", 0)
    if diff > 5:
        mood = "明显回暖"
    elif diff > 0:
        mood = "小幅回暖"
    elif diff == 0:
        mood = "持平"
    elif diff >= -8:
        mood = "小幅降温"
    else:
        mood = "明显降温"
    hl.append(f"情绪：涨停 {m['limit_up']} 家（较前日 {diff:+d} 家），炸板率约 "
              f"{(m['open_num'] / max(m['limit_up'] + m['open_num'], 1) * 100):.0f}%，"
              f"连板高度 {m.get('max_board', '—')}，短线情绪{mood}。")
    rot = report.get("rotation") or {}
    if rot.get("has_prev"):
        new_names = [x["name"] for x in rot.get("new", [])][:5]
        drop_names = [x["name"] for x in rot.get("dropped", [])][:5]
        hl.append("轮动：" + ("新晋 " + "、".join(new_names) if new_names else "无新晋热点")
                  + "；" + ("退潮 " + "、".join(drop_names) if drop_names else "无退潮板块") + "。")
    headline = (f"{report['date']} {hi[0]['name'] if hi else ''}领衔，"
                f"涨停 {m['limit_up']} 家情绪{mood}")
    text = (f"{report['date']}，{idx_txt}。{hl[0] if hl else ''}{hl[1] if len(hl) > 1 else ''}"
            f"{hl[2] if len(hl) > 2 else ''}")
    return {"headline": headline, "highlights": hl, "text": text}


def md_brief(report):
    lines = [f"# {report['date']} 同花顺热门板块复盘", "", f"> {report['brief']['headline']}", ""]
    idx = " ｜ ".join(f"{i['name']} {i['pct']:+.2f}%" for i in report["indices"])
    lines += [idx, ""]
    for b in report["brief"]["highlights"]:
        lines.append(f"- {b}")
    lines += ["", "## 热门行业 Top 8", "", "| 排名 | 板块 | 涨跌幅 | 成交额(亿) | 主力净流入(亿) | 涨停 | 热度 | 核心原因 |",
              "|---|---|---|---|---|---|---|---|"]
    for x in report["hot_industry"]:
        why = x["reasons"][1]["text"] if len(x["reasons"]) > 1 else ""
        why = re.sub(r"^板块内 \d+ 只涨停股给出直接催化 — ", "涨停：", why)[:90]
        lines.append(f"| {x['rank']} | {x['name']} | {x['pct']:+.2f}% | {x['amount']:.1f} | "
                     f"{x['net_inflow']:+.2f} | {len(x['limit_up_hits'])} | {x['score']} | {why} |")
    lines += ["", "## 热门概念 Top 10", "", "| 排名 | 概念 | 涨跌幅 | 主力净流入(亿) | 涨停 | 热度 | 核心原因 |",
              "|---|---|---|---|---|---|---|"]
    for x in report["hot_concept"]:
        if x["limit_up_hits"]:
            why = "涨停：" + "；".join(f"{h['name']}({h['reason']})" for h in x["limit_up_hits"][:2])
        elif x["news_hits"]:
            why = "消息：" + x["news_hits"][0]["title"]
        else:
            why = "无直接催化，资金/龙头带动"
        lines.append(f"| {x['rank']} | {x['name']} | {x['pct']:+.2f}% | {x['net_inflow']:+.2f} | "
                     f"{len(x['limit_up_hits'])} | {x['score']} | {why[:80]} |")
    lines.append("")
    return "\n".join(lines)


# ------------------------------------------------------------------ main
def main():
    hm = NOW.strftime("%H:%M")
    if NOW.weekday() < 5 and "09:00" <= hm < "15:05":
        raise SystemExit("[collect] 盘中时段（09:00-15:05）同花顺返回的是当日实时行情，而日K线仍是上一交易日，"
                         "写入会污染历史报告；已终止，请在收盘后（15:40 之后更稳）运行。")
    # 1) trade dates from 同花顺 index kline
    bars = trade_bars("sz_399001", 12)["bars"]
    if not bars:
        raise SystemExit("无法获取指数K线")
    today = bars[-1]["date"]
    target = f"{today[:4]}-{today[4:6]}-{today[6:]}"
    prev_dates = [b["date"] for b in bars[:-1]]
    prev_date = f"{prev_dates[-1][:4]}-{prev_dates[-1][4:6]}-{prev_dates[-1][6:]}" if prev_dates else ""
    intraday = "15:05" > NOW.strftime("%H:%M") >= "09:30" and target == NOW.strftime("%Y-%m-%d")
    session = "盘中快照" if intraday else "收盘复盘"
    print(f"[collect] trade date {target} ({session}), prev {prev_date}")

    raw_dir = RAW / target
    raw_dir.mkdir(parents=True, exist_ok=True)

    # 2) fetch raw sources
    indices = []
    for code, name, path in INDEX_DEFS:
        try:
            raw_bars = trade_bars(path, 8)["bars"]
            # 去重（盘前/盘中同花顺偶尔返回重复或未完成的当日K线）并只保留 <= 目标交易日
            uniq = {}
            for x in raw_bars:
                if x["date"] <= today and x["close"] > 0 and x["amount"] > 0:
                    uniq[x["date"]] = x
            b = [uniq[k] for k in sorted(uniq)]
            if len(b) < 2:
                raise RuntimeError(f"insufficient bars {len(b)}")
            last, prev = b[-1], b[-2]
            pct = (last["close"] / prev["close"] - 1) * 100 if prev["close"] else 0
            indices.append({"code": code, "name": name, "price": round(last["close"], 2),
                            "pct": round(pct, 2), "amount": round(last["amount"] / 1e8, 1)})
        except Exception as e:  # noqa
            print("index fail", name, e)

    concepts_raw = fetch_concept_flow()
    industries_raw = fetch_industries(today)
    lu = fetch_limit_up(target)
    prev_lu = fetch_limit_up(prev_date, limit=1, full=False) if prev_date else {"total": 0}
    news = fetch_news(target)
    events = fetch_events()
    print(f"[collect] concepts {len(concepts_raw)}, industries {len(industries_raw)}, "
          f"limit_up {lu['total']}, prev_limit_up {prev_lu['total']}, news {len(news)}, events {len(events)}")
    # 一致性校验：K线尚未更新到今日（target != 今天）时，实时资金流若与已存档报告明显不符，
    # 说明当前是盘中或盘后K线滞后，实时数据已属于新交易日，终止以避免覆盖历史报告。
    now_date = NOW.strftime("%Y-%m-%d")
    if target != now_date:
        existing = load_json(REPORTS / f"{target}.json", None)
        if existing:
            old_map = {x.get("name"): x.get("pct") for x in existing.get("hot_industry", [])}
            diffs = [abs(r["pct"] - old_map[r["name"]]) for r in industries_raw
                     if r.get("name") in old_map and old_map[r["name"]] is not None]
            if diffs and max(diffs) > 0.05:
                raise SystemExit(
                    f"[collect] 实时资金流快照与 {target} 已存档报告不一致（最大涨跌幅偏差 {max(diffs):.2f}%），"
                    "说明同花顺日K线尚未更新到最新交易日或当前仍为盘中数据，已终止且不覆盖历史报告，请稍后重试。")
    if len(concepts_raw) < 330 or len(industries_raw) < 85:
        raise SystemExit(f"[collect] 数据不完整（concepts={len(concepts_raw)}, industries={len(industries_raw)}），"
                         "已终止且不覆盖已有报告，请稍后重试。")

    # stock -> concepts via F10
    lu_items = lu["items"]
    sc_pairs = pmap(fetch_stock_concepts, [x["code"] for x in lu_items], workers=8)
    stock_concepts = {code: lst for code, lst in sc_pairs}
    save_json(raw_dir / "stock_concepts.json", stock_concepts)
    save_json(raw_dir / "limit_up.json", lu)
    save_json(raw_dir / "concept_flow.json", concepts_raw)
    save_json(raw_dir / "industry.json", industries_raw)
    save_json(raw_dir / "news.json", news)
    save_json(raw_dir / "events.json", events)
    save_json(raw_dir / "indices.json", indices)

    # concept clid map from cached universe (built by backfill.py) + F10 clids
    universe = load_json(DATA / "concept_universe.json", {}) or {}
    # universe: {cid: {"code": clid, "name": name, "intro": str}}
    clid_to_cid = {v["code"]: cid for cid, v in universe.items() if v.get("code")}
    clid_to_name = {v["code"]: v.get("name") for cid, v in universe.items() if v.get("code")}
    for lst in stock_concepts.values():
        for c in lst:
            clid_to_name.setdefault(c["code"], c["name"])

    # 3) build concept universe rows
    concepts = []
    for c in concepts_raw:
        name = c["name"]
        if "ST" in name.upper() or name in BLOCKLIST:
            continue
        if c["pct"] <= 0:
            continue
        concepts.append(dict(c, type="概念"))
    # all concepts for market stats (before filtering)
    concept_up = sum(1 for c in concepts_raw if c["pct"] > 0)
    industry_up = sum(1 for c in industries_raw if c["pct"] > 0)

    # 4) limit-up mapping helpers
    lu_by_code = {x["code"]: x for x in lu_items}

    def hit_obj(item, is_leader=False):
        return {"code": item["code"], "name": item["name"], "reason": item["reason"],
                "days": item["days"], "pct": round(item["pct"], 2), "is_leader": is_leader,
                "first_time": item["first_time"]}

    # concepts: exact F10 mapping (clid -> cid/name) + keyword fallback
    concept_hits = {}
    for c in concepts:
        name, cid = c["name"], c["cid"]
        kws = keywords_for(name)
        hits, seen = [], set()
        for item in lu_items:
            exact = False
            for sc in stock_concepts.get(item["code"], []):
                cname = clid_to_name.get(sc["code"], sc["name"])
                if cname == name or clid_to_cid.get(sc["code"]) == cid or sc["name"] == name:
                    exact = True
                    break
            if not exact:
                reason = item["reason"]
                exact = any(kw_match(k, reason) for k in kws if len(k) >= 2) and len(
                    [k for k in kws if kw_match(k, reason)]) >= 1 and name not in ("半导体",)
                # 仅对“XX概念”类且核心词足够长的做关键词兜底，避免宽泛误命中
                if exact:
                    core = re.sub(r"(概念|板块|指数)$", "", name)
                    exact = len(core) >= 3 and kw_match(core, reason)
            if exact and item["code"] not in seen:
                seen.add(item["code"])
                hits.append(hit_obj(item, is_leader=(item["name"] == c["leader"])))
        hits.sort(key=lambda x: (-x["is_leader"], -x["pct"]))
        concept_hits[cid] = hits

    # industries: preliminary score -> fetch constituents for top candidates -> exact mapping
    for c in industries_raw:
        c["type"] = "行业"
    # preliminary (no limit-up) ranking to pick candidates for constituent fetching
    prelim = sorted([c for c in industries_raw if c["pct"] > 0],
                    key=lambda x: -(clamp(x["amount"] / 800) * 28 + clamp(x["net_inflow"] / 40) * 22
                                     + clamp(x["pct"] / 3) * 22))
    cand = [c["code"] for c in prelim[:14]]
    ind_details = {r["code"]: r for r in pmap(lambda code: fetch_industry_detail(code), cand, workers=6)}
    save_json(raw_dir / "industry_details.json", ind_details)
    lu_codes = set(lu_by_code)
    industry_hits = {}
    for c in industries_raw:
        d = ind_details.get(c["code"])
        hits = []
        if d:
            mem = set(d["constituents"])
            for item in lu_items:
                if item["code"] in mem:
                    hits.append(hit_obj(item, is_leader=(item["name"] == c["leader"])))
        # keyword fallback for industries without fetched constituents
        if not d:
            kws = keywords_for(c["name"])
            for item in lu_items:
                if any(len(k) >= 2 and kw_match(k, item["reason"]) for k in kws):
                    hits.append(hit_obj(item, is_leader=(item["name"] == c["leader"])))
        hits.sort(key=lambda x: (-x["is_leader"], -x["pct"]))
        industry_hits[c["code"]] = hits

    # 5) enrich concepts with news/events and score
    for c in concepts:
        name = c["name"]
        kws = keywords_for(name)
        prim, alias = keyword_sets(name)
        watch = [c["leader"]] + [h["name"] for h in concept_hits.get(c["cid"], [])]
        nh, nw = match_news(news, prim, alias, watch, 3)
        c["keywords"] = kws
        c["limit_up_hits"] = concept_hits.get(c["cid"], [])
        c["news_hits"] = nh
        c["news_weight"] = nw
        c["events"] = match_events(events, name, kws)
        upc = 0
        if c["members"]:
            # 若无上涨家数，用涨停家数+涨跌幅粗略估计不写入；仅记 0
            upc = 0
        c["up_count"] = upc
        c["score"] = score_concept(c)
    hot_c = sorted([c for c in concepts if c["score"] > 0], key=lambda x: (-x["score"], -x["pct"]))[:10]

    # 6) enrich industries
    for c in industries_raw:
        name = c["name"]
        kws = keywords_for(name)
        prim, alias = keyword_sets(name)
        watch = [c["leader"]] + [h["name"] for h in industry_hits.get(c["code"], [])]
        nh, nw = match_news(news, prim, alias, watch, 3, alias_strong=True)
        c["keywords"] = kws
        c["limit_up_hits"] = industry_hits.get(c["code"], [])
        c["news_hits"] = nh
        c["news_weight"] = nw
        c["events"] = match_events(events, name, kws)
        c["score"] = score_industry(c)
    hot_i = sorted([c for c in industries_raw if c["pct"] > 0 and c["score"] > 0],
                   key=lambda x: (-x["score"], -x["pct"]))[:8]

    # 7) details (intro + index code + top stocks) for hot concepts
    for c in hot_c:
        d = universe.get(c["cid"]) or fetch_concept_detail(c["cid"], c["name"])
        live = fetch_concept_detail(c["cid"], c["name"])
        c["code"] = d.get("code") or live.get("index_code") or ""
        c["index_code"] = c["code"]
        c["intro"] = d.get("intro") or live.get("intro") or ""
        c["top_stocks"] = live.get("stocks") or []
        if not c["leader_code"] and c["top_stocks"]:
            c["leader_code"] = c["top_stocks"][0]["code"]
    for c in hot_i:
        d = ind_details.get(c["code"]) or {}
        c["top_stocks"] = d.get("stocks") or []
        c["intro"] = ""

    # 8) finalize ordering/ranks and reasons
    for i, c in enumerate(hot_i, 1):
        c["rank"] = i
        c["type"] = "行业"
        c["reasons"] = build_reasons(c, "行业")
        c["summary"] = summary_text(c, "行业")
    for i, c in enumerate(hot_c, 1):
        c["rank"] = i
        c["type"] = "概念"
        c["reasons"] = build_reasons(c, "概念")
        c["summary"] = summary_text(c, "概念")

    # 9) market stats & prev report / history
    max_board = ""
    for item in lu_items:
        d = item["days"]
        m = re.match(r"(\d+)天(\d+)板", d or "")
        val = int(m.group(1)) if m else (1 if d == "首板" else 0)
        if not max_board or val > max_board[0]:
            max_board = (val, d)
    market = {
        "limit_up": lu["total"],
        "limit_up_prev": int(prev_lu.get("total") or 0),
        "open_num": sum(1 for x in lu_items if x.get("open_num", 0) > 0) if False else None,
        "max_board": max_board[1] if max_board else "—",
        "concept_up": concept_up,
        "concept_total": len(concepts_raw),
        "industry_up": industry_up,
        "industry_total": len(industries_raw),
        "limit_up_stocks": lu_items,
    }
    # 炸板家数：同花顺涨停池 open_num>0 表示曾开板，但不能代表炸板总数；用炸板池接口更准
    try:
        zha = http_json("https://data.10jqka.com.cn/dataapi/limit_up/open_limit_pool?"
                        f"page=1&limit=1&field=199112,10,9001,330323,330324,330325,9002,330329,133971,"
                        f"133970,1968584,3475914&filter=HS,GEM2STAR&order_field=330324&order_type=0&date={today}",
                        ref="https://data.10jqka.com.cn/datacenterph/limitup/limtupInfo.html")
        market["open_num"] = int(((zha.get("data") or {}).get("page") or {}).get("total") or 0)
    except Exception:
        market["open_num"] = sum(1 for x in lu_items if x.get("open_num", 0) > 0)
    # 连板家数
    market["lianban"] = sum(1 for x in lu_items if re.search(r"天\d+板", x.get("days") or ""))

    prev_report = load_json(REPORTS / f"{prev_date}.json") if prev_date else None
    prev_hist = load_json(HISTORY / f"{prev_date}.json") if prev_date else None
    prev_src = prev_report or prev_hist
    rotation = {"has_prev": bool(prev_src), "prev_date": prev_date if prev_src else "", "prev_mode": (prev_src or {}).get("mode", "")}

    def apply_rotation(hot, prev_list, kind_key):
        prev_map = {}
        for idx, x in enumerate(prev_list or [], 1):
            prev_map[x["name"]] = x.get("rank", idx)
        new, continued = [], []
        for c in hot:
            pr = prev_map.get(c["name"])
            c["prev_rank"] = pr
            c["rank_change"] = (pr - c["rank"]) if pr else None
            c["status"] = "延续" if pr else "新晋"
            (continued if pr else new).append({"name": c["name"], "type": c["type"], "rank": c["rank"],
                                               "prev_rank": pr, "pct": c["pct"]})
        cur_names = {c["name"] for c in hot}
        dropped = [{"name": n, "type": hot[0]["type"] if hot else kind_key, "prev_rank": r}
                   for n, r in prev_map.items() if n not in cur_names]
        dropped.sort(key=lambda x: x["prev_rank"] if x["prev_rank"] is not None else 99)
        return new, continued, dropped

    if prev_src:
        n1, c1, d1 = apply_rotation(hot_i, prev_src.get("hot_industry"), "行业")
        n2, c2, d2 = apply_rotation(hot_c, prev_src.get("hot_concept"), "概念")
        rotation.update({
            "new": n1 + n2, "continued": c1 + c2,
            "dropped": d1 + d2,
            "new_industry": n1, "new_concept": n2,
            "dropped_industry": d1, "dropped_concept": d2,
        })
    else:
        for c in hot_i + hot_c:
            c["prev_rank"], c["rank_change"], c["status"] = None, None, "—"

    report = {
        "date": target, "mode": "full", "session": session,
        "generated_at": NOW.strftime("%Y-%m-%d %H:%M:%S"),
        "source": "同花顺",
        "indices": indices,
        "market": market,
        "hot_industry": hot_i,
        "hot_concept": hot_c,
        "rotation": rotation,
    }
    report["brief"] = build_brief(report, prev_src)
    save_json(REPORTS / f"{target}.json", report)
    md_dir = DATA / "daily"
    md_dir.mkdir(exist_ok=True)
    (md_dir / f"{target}.md").write_text(md_brief(report), encoding="utf-8")

    # 10) update dates index
    refresh_dates_index()
    print("[collect] done ->", REPORTS / f"{target}.json")
    print("  hot_industry:", " | ".join(f"{x['rank']}.{x['name']} {x['pct']:+.2f}% {x['score']} (涨停{len(x['limit_up_hits'])})" for x in hot_i))
    print("  hot_concept :", " | ".join(f"{x['rank']}.{x['name']} {x['pct']:+.2f}% {x['score']} (涨停{len(x['limit_up_hits'])},新闻{len(x['news_hits'])})" for x in hot_c))
    print("  brief:", report["brief"]["headline"])


def refresh_dates_index():
    dates = {}
    for p in sorted(REPORTS.glob("*.json")):
        d = p.stem
        r = load_json(p) or {}
        dates[d] = {"mode": "full", "label": r.get("session", "收盘复盘"),
                    "top_industry": (r.get("hot_industry") or [{}])[0].get("name", ""),
                    "top_concept": (r.get("hot_concept") or [{}])[0].get("name", ""),
                    "limit_up": (r.get("market") or {}).get("limit_up", 0)}
    for p in sorted(HISTORY.glob("*.json")):
        d = p.stem
        if d in dates:
            continue
        r = load_json(p) or {}
        dates[d] = {"mode": r.get("mode", "market"), "label": "行情回测",
                    "top_industry": (r.get("hot_industry") or [{}])[0].get("name", ""),
                    "top_concept": (r.get("hot_concept") or [{}])[0].get("name", ""),
                    "limit_up": (r.get("market") or {}).get("limit_up", None)}
    ordered = [{"date": d, **v} for d, v in sorted(dates.items(), reverse=True)]
    save_json(DATA / "dates.json", ordered)


if __name__ == "__main__":
    main()
