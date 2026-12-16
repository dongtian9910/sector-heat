# -*- coding: utf-8 -*-
"""Shared helpers for the 同花顺 hot-sector pipeline (stdlib only)."""
import gzip
import json
import math
import re
import ssl
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RAW = ROOT / "raw"
SITE = ROOT / "site"
REPORTS = DATA / "reports"
HISTORY = DATA / "history"

for _p in (DATA, RAW, SITE, REPORTS, HISTORY):
    _p.mkdir(parents=True, exist_ok=True)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

_SSL = ssl.create_default_context()
_SSL.check_hostname = False
_SSL.verify_mode = ssl.CERT_NONE


def http_get(url, ref="https://q.10jqka.com.cn/", encoding="gb18030", tries=4, timeout=15):
    """GET with retries; returns decoded text."""
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA,
                "Referer": ref,
                "Accept": "*/*",
                "Accept-Language": "zh-CN,zh;q=0.9",
                "Connection": "close",
            })
            with urllib.request.urlopen(req, timeout=timeout, context=_SSL) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
            for enc in (encoding, "utf-8", "gb18030"):
                try:
                    return raw.decode(enc)
                except Exception:
                    continue
            return raw.decode("gb18030", "ignore")
        except Exception as e:  # noqa
            last = e
            time.sleep(0.7 * (i + 1))
    raise last  # type: ignore


def http_json(url, ref="https://data.10jqka.com.cn/", tries=4, timeout=15):
    txt = http_get(url, ref=ref, encoding="utf-8", tries=tries, timeout=timeout)
    return json.loads(txt)


def jsonp(text):
    a = text.find("(")
    b = text.rfind(")")
    return json.loads(text[a + 1:b])


def num(x, default=0.0):
    if x is None:
        return default
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip().replace(",", "").replace("%", "").replace("&nbsp;", "")
    if s in ("", "--", "-", "None", "null"):
        return default
    mult = 1.0
    if s.endswith("亿"):
        s = s[:-1]
    elif s.endswith("万"):
        s = s[:-1]
        mult = 1e-4
    try:
        return float(s) * mult
    except Exception:
        return default


def clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def strip_tags(s):
    s = re.sub(r"<script.*?</script>|<style.*?</style>", "", s or "", flags=re.S)
    s = re.sub(r"<[^>]+>", "", s)
    s = s.replace("&nbsp;", " ").replace("&amp;", "&").replace("&quot;", '"')
    return re.sub(r"\s+", " ", s).strip()


def load_json(path, default=None):
    p = Path(path)
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path, obj):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def pmap(fn, items, workers=10):
    items = list(items)
    if not items:
        return []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(fn, items))


def trade_bars(path="sz_399001", n=30):
    """Daily bars from 同花顺 kline: list of dict(date, open, high, low, close, amount)."""
    txt = http_get(f"https://d.10jqka.com.cn/v6/line/{path}/01/last{n}.js",
                   ref="https://q.10jqka.com.cn/")
    d = jsonp(txt)
    out = []
    for seg in (d.get("data") or "").split(";"):
        p = seg.split(",")
        if len(p) < 7:
            continue
        out.append({
            "date": p[0],
            "open": num(p[1]), "high": num(p[2]), "low": num(p[3]), "close": num(p[4]),
            "volume": num(p[5]), "amount": num(p[6]),
        })
    return {"name": d.get("name"), "bars": out}


def iso_to_hhmm(ts):
    try:
        return datetime.fromtimestamp(int(ts)).strftime("%H:%M")
    except Exception:
        return ""


def ts_to_str(ts, fmt="%m-%d %H:%M"):
    try:
        return datetime.fromtimestamp(int(ts)).strftime(fmt)
    except Exception:
        return ""
