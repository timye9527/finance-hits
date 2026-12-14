#!/usr/bin/env python3
"""访谈栏目雷达 —— 每周一跟周报一起跑,专盯香港财经访谈栏目(播放列表级别)。

为什么单独做:周报 collect.py 按「频道 /videos 最新 40 条 + 当周发布」抓,会漏三类东西:
  1. 不在频道名单里的媒体号(HKET 两档访谈 2026-07 开播,整整 5 个月没进周报);
  2. 上线两周后还在涨的「慢热」访谈(有一集 20 天涨了 14.5 万,当周快照看不出来);
  3. 同一嘉宾在不同台、不同切法的对照(同一位嘉宾同一个台:人生向 45.8 万 vs 行情向 13.3 万)。

公开 / 私有两份输出:
  data/interviews/<周>.json 和 episodes.json —— 只有同行栏目,进公开仓库、渲染进周报;
  studies/interview-bench/radar/ —— 本地私有(.git/info/exclude 排除),own_series.json 里的
  自家栏目只在这里抓、存、比,含自家的全量快照也只写这里。

做法(2026-12 起走 YouTube Data API,和 collect_api.py 同一把密钥,云端可跑,每周约 60 额度):
每档栏目拉一次播放列表,逐集拿准确日期/播放/点赞/评论(每周全部刷新)。
每周存一份快照,和上周快照相减得到每集周增量。

运行:  python3 interviews.py            # 写 data/interviews/<上一ISO周>.json + 打印摘要
       python3 interviews.py --no-fetch  # 只用已有数据重算(调试用)
"""
import argparse, datetime, json, os, pathlib, re, statistics, sys, urllib.error, urllib.parse, urllib.request

ROOT = pathlib.Path(__file__).parent
OUT = ROOT / "data" / "interviews"
API = "https://www.googleapis.com/youtube/v3/"
KEY = os.environ.get("YOUTUBE_API_KEY")   # 云端走环境的 network secret(X-Goog-Api-Key),本机才需要设这个
META = {}
TODAY = datetime.date.today()
ISO = (TODAY - datetime.timedelta(days=7)).isocalendar()
WEEK = f"{ISO[0]}-W{ISO[1]:02d}"
WEEK_START = datetime.date.fromisocalendar(ISO[0], ISO[1], 1)
WEEK_END = WEEK_START + datetime.timedelta(days=6)
PRIV = ROOT / "studies" / "interview-bench" / "radar"   # 本地私有目录,见上
KOL = pathlib.Path.home() / "kol-desk" / "kol.json"   # 本地嘉宾别名表,用来认同一个嘉宾;没有就跳过同嘉宾对照

# (频道, 栏目, 播放列表, 形态)。形态:人物=人生/故事为主;行情=市况观点为主;混合。
# 新栏目直接加一行;播放列表 id 从频道「播放清單」页拿。
SERIES = [
    ("HKET", "Fin．Tech多視角", "PLSIfYoQr_WrI", "人物"),
    ("HKET", "美股FocUS", "PLNVklNKo5vxM", "行情"),
    ("HKET", "ET財智TALK", "PLw1D7LF5fHU3jO16sbcqIaIwkkMVLoRGK", "行情"),
    ("光大", "一Pair傾", "PLMRVReKnBjE0", "人物"),
    ("光大", "名人說", "PLPMRAh-3v6PGKS-Ka2plVp493pRjHhNcR", "人物"),
    ("光大", "數金視野", "PLPMRAh-3v6PG-GQty84lWQnuVjkK4XAWW", "行情"),
    ("光大", "每週HOT Talk", "PLPMRAh-3v6PEJ3q2AjapUIayinv0UhsyC", "行情"),
    ("華泰·漲樂", "點止訪問咁簡單", "PL3dJDMKR3Dk8gY_sHrrLc4xRwehkTigCt", "混合"),
    ("老虎", "See虎有請", "PL35T8DJQmE7QG-uNG7ACJqPJ5oewmaty2", "混合"),
    ("富途", "牛牛已留座", "PLSI_7n1AVkzlEMqkT7dLySFoMo38uIihV", "行情"),
    ("Finance730", "得嫻講經", "PLZzk3lr_ZodLrQhSovjZHIHpoypdx6yLE", "人物"),
    ("Finance730", "股壇C見", "PLZzk3lr_ZodJB46sDAWk2RkCGas8Pn9r1", "行情"),
    ("Finance730", "邊個夠你葳", "PLZzk3lr_ZodJlqkEzWvbf87ZOIY5Rgzdm", "人物"),
    # 2026-12-14 加:媒体号和保险公司做的访谈,播放不输券商(香港01 两档中位 20 万+)
    ("香港01", "同你搵錢", "PLDewNDrlYKC0", "人物"),
    ("香港01", "財策相對論", "PLnawJflSeznqwhde70zR4-RQBtObssPWJ", "混合"),
    ("香港01", "智庫‧傳承", "PLHyOn2GB5cLY", "混合"),
    ("Bowtie保泰", "Make ___ Good Again", "PLfmFq3fR0UwYBGbtJxgmzm1s-X5ivddCn", "人物"),
]
SLOW_MIN_AGE = 14        # 上线满 14 天才算「慢热」
SLOW_GAIN = 10000        # 一周还涨 ≥1 万
SLOW_PCT = 0.15          # 或一周还涨 ≥15%(且 ≥3,000)
CJK = re.compile(r"[\u3400-\u9fff]")
META_KEEP = ["id", "title", "upload_date", "view_count", "like_count", "comment_count", "duration", "description"]


def call(endpoint, **params):
    if KEY:
        params["key"] = KEY
    url = API + endpoint + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.load(r)


def seconds(iso):
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return None
    d, h, mi, se = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + se


def flat(pl):
    """一个播放列表的全部集数(官方接口):playlistItems 拿 id,videos.list 一次补齐日期/播放/赞/评论/时长。
    已删除或私享的集 videos.list 不返回,直接跳过。完整元数据存进 META,full_meta 不再另外请求。"""
    ids, token = [], None
    try:
        while True:
            q = dict(part="contentDetails", playlistId=pl, maxResults=50)
            if token:
                q["pageToken"] = token
            d = call("playlistItems", **q)
            ids += [it["contentDetails"]["videoId"] for it in d.get("items", [])]
            token = d.get("nextPageToken")
            if not token:
                break
        out = []
        for i in range(0, len(ids), 50):
            for v in call("videos", part="snippet,statistics,contentDetails", id=",".join(ids[i:i + 50])).get("items", []):
                sn, st = v["snippet"], v.get("statistics", {})
                num = lambda k: int(st[k]) if k in st else None
                META[v["id"]] = {"id": v["id"], "title": sn.get("title"),
                                 "upload_date": sn["publishedAt"][:10].replace("-", ""),
                                 "view_count": num("viewCount"), "like_count": num("likeCount"),
                                 "comment_count": num("commentCount"),
                                 "duration": seconds(v.get("contentDetails", {}).get("duration")),
                                 "description": (sn.get("description") or "")[:600]}
                out.append({"id": v["id"], "title": sn.get("title"), "view_count": num("viewCount")})
        return out
    except urllib.error.HTTPError as e:
        if e.code in (400, 401, 403):
            print(f"[api] HTTP {e.code} -- 密钥失效或额度用完? {e.read()[:200]!r}", file=sys.stderr)
        return None
    except (urllib.error.URLError, TimeoutError, ValueError):
        return None


def full_meta(ids):
    return {i: META[i] for i in ids if i in META}


def paid(v, l, c):
    """与周报同一口径:点赞 ≥1000 不标;否则赞率低于分档红线且评论稀少才标「疑似投流」。
    播放不到 1 万的不判:那是没人看,不是买量(周报本身也只看 1.2 万以上的视频)。"""
    if not v or l is None or v < 10000:
        return None
    if l >= 1000:
        return False
    # 2026-11-16 起与 build.py classify() 同一条:赞率低且评论几乎为零(≤0.2/千)才算;娱乐向访谈赞率低但评论正常,不标
    lr, cr = l / v * 1000, (c or 0) / v * 1000
    line = 4 if v >= 5e5 else 7 if v >= 1e5 else 8 if v >= 3e4 else 6
    return (v >= 15000 and lr < line and cr < 0.2) or (v >= 3e4 and (c or 0) <= 5 and lr < 8)


def guests():
    # 本机有 kol-desk 的别名表就用它;云端没有,退回仓库里的 interview_guests.json(只有公开人名,首批取自 W50 本机雷达的同嘉宾名单)
    people = []
    for f in (KOL, ROOT / "interview_guests.json"):
        try:
            people = json.loads(f.read_text()).get("people", [])
            break
        except (OSError, ValueError):
            continue
    out = []
    for p in people:
        names = [a for a in ([p.get("name")] + (p.get("aliases") or [])) if a and len(a) >= 3]
        if names:
            out.append((p.get("name"), names))
    return out


def own_series():
    """自家栏目只放在私有目录的 own_series.json:[[频道, 栏目, 播放列表, 形态], ...]。"""
    try:
        return [tuple(x) for x in json.loads((PRIV / "own_series.json").read_text())]
    except (OSError, ValueError):
        return []


def same_guest(eps):
    out = []
    for gname, names in guests():
        hit = [e for e in eps if e["age"] <= 365 and any(n in (e["title"] or "") for n in names)]
        if len({(e["channel"], e["series"]) for e in hit}) >= 2:
            out.append({"guest": gname, "eps": sorted([{k: e[k] for k in ("id", "channel", "series", "kind", "date", "views")} for e in hit],
                                                     key=lambda x: -x["views"])})
    return out


def load(f):
    return json.loads(f.read_text()) if f.exists() else {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-fetch", action="store_true")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    PRIV.mkdir(parents=True, exist_ok=True)
    OWN = own_series()
    own_keys = {(ch, name) for ch, name, _, _ in OWN}
    is_own = lambda s: (s.get("channel"), s.get("series")) in own_keys
    store = {**load(OUT / "episodes.json"), **load(PRIV / "episodes_own.json")}
    # 上周快照:优先用私有全量(含自家栏目),没有再用公开那份
    prev = sorted({p.stem for d in (OUT, PRIV) for p in d.glob("20*-W*.json") if p.stem < WEEK})
    prev_views = (load(PRIV / f"{prev[-1]}.json") or load(OUT / f"{prev[-1]}.json")).get("views", {}) if prev else {}

    views, errors = {}, []
    for ch, name, pl, kind in SERIES + OWN:
        if a.no_fetch:
            break
        ents = flat(pl)
        if ents is None:
            errors.append(f"{ch}/{name}")
            print(f"[series] {ch}/{name}: ERROR", flush=True)
            continue
        for e in ents:
            views[e["id"]] = e.get("view_count")
            s = store.setdefault(e["id"], {"title": e.get("title"), "first_seen": TODAY.isoformat()})
            s.update({"channel": ch, "series": name, "kind": kind})
            if e.get("timestamp") and not s.get("approx_date"):   # 「3 天前」换算的近似日期,误差一两天
                s["approx_date"] = datetime.date.fromtimestamp(e["timestamp"]).strftime("%Y%m%d")
        print(f"[series] {ch}/{name}: {len(ents)}", flush=True)
    if a.no_fetch:
        views = (load(PRIV / f"{WEEK}.json") or load(OUT / f"{WEEK}.json"))["views"]

    def age(s):
        d = s.get("upload_date") or s.get("approx_date")
        return (TODAY - datetime.datetime.strptime(d, "%Y%m%d").date()).days if d else None
    # 只给近 3 周的新集补抓准确日期/点赞/评论;老集用片单自带的近似日期就够判断「慢热」
    need = [i for i, s in store.items() if i in views and not s.get("upload_date") and age(s) is not None and age(s) <= 21]
    # 新集要日期;最近 30 天上线的集每周刷新赞/评论(早期互动最能看出是不是投流)
    recent = [i for i, s in store.items() if s.get("upload_date") and i in views and
              (TODAY - datetime.datetime.strptime(s["upload_date"], "%Y%m%d").date()).days <= 30]
    # 片单按英文界面拉(近似日期只认英文的「3 days ago」),有英文译名的集会拿到英文标题。
    # 这种集补抓一次单集信息(默认给原语言标题),抓到后有了 upload_date 就不会再重抓。
    retitle = [i for i, s in store.items() if i in views and not s.get("upload_date")
               and s.get("title") and not CJK.search(s["title"]) and i not in need]
    if not a.no_fetch:   # 接口每次都拿到全部集的元数据,直接全量刷新
        for i, m in META.items():
            store.setdefault(i, {}).update(m)
        need = recent = retitle = []
    if not a.no_fetch and (need or recent or retitle):
        print(f"[meta] new {len(need)} + refresh {len(recent)} + 原文标题 {len(retitle)}", flush=True)
        for i, m in full_meta(need + recent + retitle).items():
            store.setdefault(i, {}).update(m)
    (OUT / "episodes.json").write_text(json.dumps({i: s for i, s in store.items() if not is_own(s)}, ensure_ascii=False, indent=0))
    (PRIV / "episodes_own.json").write_text(json.dumps({i: s for i, s in store.items() if is_own(s)}, ensure_ascii=False, indent=0))

    # ---- 计算 ----
    eps = []
    for i, v in views.items():
        s = store.get(i, {})
        ds = s.get("upload_date") or s.get("approx_date")
        if not ds or v is None:
            continue
        d = datetime.datetime.strptime(ds, "%Y%m%d").date()
        pv = prev_views.get(i)
        eps.append({"id": i, "channel": s["channel"], "series": s["series"], "kind": s["kind"], "title": s.get("title"),
                    "date": d.isoformat(), "age": (TODAY - d).days, "views": v,
                    "likes": s.get("like_count"), "comments": s.get("comment_count"),
                    "gain": (v - pv) if pv is not None else None,
                    "paid": paid(v, s.get("like_count"), s.get("comment_count"))})
    new = sorted([e for e in eps if WEEK_START.isoformat() <= e["date"] <= WEEK_END.isoformat()], key=lambda e: -e["views"])
    slow = sorted([e for e in eps if e["age"] >= SLOW_MIN_AGE and e["gain"] is not None and
                   (e["gain"] >= SLOW_GAIN or (e["gain"] >= 3000 and e["gain"] / max(e["views"] - e["gain"], 1) >= SLOW_PCT))],
                  key=lambda e: -e["gain"])
    table = []
    for ch, name, pl, kind in SERIES + OWN:
        se = sorted([e for e in eps if e["series"] == name and e["channel"] == ch], key=lambda e: e["date"])
        last90 = [e for e in se if e["age"] <= 90]
        last = se[-6:]
        gaps = [(datetime.date.fromisoformat(b["date"]) - datetime.date.fromisoformat(a2["date"])).days for a2, b in zip(last, last[1:])]
        table.append({"channel": ch, "series": name, "kind": kind, "eps_total": len(se), "eps_90d": len(last90),
                      "median_90d": int(statistics.median([e["views"] for e in last90])) if last90 else None,
                      "best_90d": max(last90, key=lambda e: e["views"])["id"] if last90 else None,
                      "latest": se[-1]["id"] if se else None, "cadence_days": statistics.median(gaps) if gaps else None,
                      # 只在有赞/评论数据、且播放 ≥1 万的集里算占比;没数据的集不进分母
                      "paid_n_90d": sum(1 for e in last90 if e["paid"]),
                      "judged_n_90d": sum(1 for e in last90 if e["paid"] is not None),
                      "paid_share_90d": (round(sum(1 for e in last90 if e["paid"]) / j, 2)
                                         if (j := sum(1 for e in last90 if e["paid"] is not None)) else None)})
    same = same_guest(eps)
    snap = {"week": WEEK, "generated": datetime.datetime.now().isoformat(timespec="seconds"),
            "range": [WEEK_START.isoformat(), WEEK_END.isoformat()], "prev": prev[-1] if prev else None,
            "errors": errors, "views": views, "new": new, "slow_burn": slow, "series": table, "same_guest": same}
    if not a.no_fetch and len(views) < 100:
        print(f"FATAL: only {len(views)} episodes -- refusing to write snapshot.", file=sys.stderr)
        sys.exit(2)
    (PRIV / f"{WEEK}.json").write_text(json.dumps(snap, ensure_ascii=False, indent=1))
    # 公开那份:去掉自家栏目的一切痕迹(片单、新集、慢热、总表、同嘉宾对照)
    pub_eps = [e for e in eps if not is_own(e)]
    pub = {**snap, "views": {i: v for i, v in views.items() if not is_own(store.get(i, {}))},
           "new": [e for e in new if not is_own(e)], "slow_burn": [e for e in slow if not is_own(e)],
           "series": [t for t in table if not is_own(t)], "same_guest": same_guest(pub_eps),
           "errors": [x for x in errors if tuple(x.split("/", 1)) not in own_keys]}
    (OUT / f"{WEEK}.json").write_text(json.dumps(pub, ensure_ascii=False, indent=1))

    print(f"\n== 访谈栏目雷达 {WEEK} ({WEEK_START}–{WEEK_END}),对照上期 {snap['prev'] or '无(本期为基线)'} ==")
    print("本周新集:")
    for e in new[:10]:
        print(f"  {e['views']:>8,}  {e['channel']}/{e['series']}  {e['title'][:48]}" + ("  [疑似投流]" if e["paid"] else ""))
    print("慢热(上线≥14天仍在涨):" + ("" if prev else " 需要上周快照,下周起出数"))
    for e in slow[:10]:
        print(f"  +{e['gain']:>7,}  ({e['age']}天) {e['channel']}/{e['series']}  {e['title'][:44]}")
    print("同嘉宾多台对照:")
    for g in same[:8]:
        print("  " + g["guest"] + ": " + " | ".join(f"{x['channel']}{x['series']}({x['kind']}) {x['views']:,}" for x in g["eps"][:4]))
    if errors:
        print("抓取失败:", ", ".join(errors))


if __name__ == "__main__":
    main()
