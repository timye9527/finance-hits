#!/usr/bin/env python3
"""Build the weekly 粤语财经爆款周报 site from data/ + curation/ into index.html.

Usage: python3 build.py [2026-W30]   (defaults to newest week in data/)
"""
import json, math, sys, html, re, datetime
from pathlib import Path

ROOT = Path(__file__).parent

# ---------- load ----------
if len(sys.argv) > 1:
    WEEK = sys.argv[1]
else:
    WEEK = sorted(p.stem for p in (ROOT / "data").glob("*.json"))[-1]

data = json.loads((ROOT / "data" / f"{WEEK}.json").read_text())
cur_path = ROOT / "curation" / f"{WEEK}.json"
cur = json.loads(cur_path.read_text()) if cur_path.exists() else {}
notes = cur.get("notes", {})

# Merge last week's archive: the collector keeps only 10 candidates per channel, so a
# prolific channel's older videos drop out of the window. Current numbers win; archived
# ones fill the gaps and provide the "发酵增量" baseline.
prev_files = sorted(p.stem for p in (ROOT / "data").glob("*.json") if p.stem < WEEK)
prev_metrics = {}
if prev_files:
    prev = json.loads((ROOT / "data" / f"{prev_files[-1]}.json").read_text())
    have = {v["id"] for v in data["videos"]}
    for v in prev["videos"]:
        # Backfilled rows carry today's counts, not last week's — using them as a delta
        # baseline would report 0% growth and misfire the 播放停滞 flag.
        if not v.get("_backfilled"):
            prev_metrics[v["id"]] = {"view_count": v.get("view_count"), "like_count": v.get("like_count"),
                                     "comment_count": v.get("comment_count")}
        if v["id"] not in have:
            v["_stale"] = True          # numbers are from last week's snapshot
            data["videos"].append(v)

# ---------- classify ----------
# ISO week boundaries derived from week label
year, wnum = WEEK.split("-W")
monday = datetime.date.fromisocalendar(int(year), int(wnum), 1)
WK_START = monday.strftime("%Y%m%d")
# The merged archive spans two weeks, so anything older than the comparison week is
# kept only as a delta baseline — never shown.
PREV_START = (monday - datetime.timedelta(days=7)).strftime("%Y%m%d")
# Upper bound matters once a file has been backfilled: without it, a later week's videos
# that landed in this file would render as if they were part of this issue.
WK_END = (monday + datetime.timedelta(days=7)).strftime("%Y%m%d")

def lpk(v):  # likes per 1000 views
    return (v.get("like_count") or 0) / max(v.get("view_count") or 1, 1) * 1000

def classify(v):
    """hit  = 爆款      播放≥3w   · 赞≥1k  · 评论≥20
       mid  = 中腰部    播放≥1.5w · 赞≥500 · 评论≥10   (选题/关键词参考层)
       paid = 疑似投流  高播放但互动断崖 — 判定优先于 hit/mid"""
    vc, lc, cc = v.get("view_count") or 0, v.get("like_count") or 0, v.get("comment_count") or 0
    # A flat <8 rule mislabels million-view organic breakouts: once content crosses
    # into a broad recommendation pool, likes per 1k naturally dilute. Keep 8 as the
    # normal red line, but lower it at larger scales; near-zero comments stays a strong
    # paid-reach signal at any scale.
    # Low likes alone isn't enough: news recaps and long interviews run a low like rate
    # yet keep normal comment density and keep growing the next week. Bought reach shows
    # low likes AND almost no comments (institutional channels sit at <=0.2 per 1k).
    # Absolute likes are the floor under both rate tests. Every item this panel has ever
    # flagged sat at 53-334 likes; a long celebrity interview pulling thousands of likes
    # is a different animal even when its rates look thin, so 1k likes clears the flag.
    paid_floor = 4 if vc >= 500000 else 7 if vc >= 100000 else 8 if vc >= 30000 else 6
    cpk = cc / max(vc, 1) * 1000
    # 2026-11-16: entertainment-leaning recaps (懒人包, 娱乐访谈) run low like rates with normal
    # comment density (0.3–0.5 per 1k) and kept getting flagged. Bought reach on this panel sits
    # at <=0.2 comments per 1k; "<=5 comments" alone also caught normal-like-rate interviews.
    if lc < 1000 and ((vc >= 15000 and lpk(v) < paid_floor and cpk < 0.2) or (vc >= 30000 and cc <= 5 and lpk(v) < 8)):
        return "paid"
    if vc >= 30000 and lc >= 1000 and cc >= 20:
        return "hit"
    if vc >= 28000 and lpk(v) >= 10:          # already at 爆款 scale, one metric short
        return "near"
    if vc >= 15000 and lc >= 500 and cc >= 10:
        return "mid"
    return "miss"

for v in data["videos"]:
    v["status"] = classify(v)
    v["lpk"] = round(lpk(v), 1)
    v["week"] = ("this" if WK_START <= v["upload_date"] < WK_END
                 else "prev" if PREV_START <= v["upload_date"] < WK_START else "older")

data["videos"] = [v for v in data["videos"] if v["week"] != "older"]

CN = [v for v in data["videos"] if v["lang"] in ("粤语", "普通话")]
EN = [v for v in data["videos"] if v["lang"] == "英语"]

def sort_v(vs):
    return sorted(vs, key=lambda x: -(x.get("view_count") or 0))

cn_this = sort_v([v for v in CN if v["week"] == "this"])
cn_prev = sort_v([v for v in CN if v["week"] == "prev"])
en_all = sort_v(EN)

STATUS_META = {
    "hit":  ("爆款", "hit"),
    "mid":  ("中腰部", "mid"),
    "near": ("差一口气", "near"),
    "paid": ("疑似投流", "paid"),
    "miss": ("未达标", "miss"),
}

def esc(s):
    return html.escape(str(s or ""))

def rich(s):
    """Render the one inline convention used by curation without accepting raw HTML."""
    return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", esc(s))

def fmt(n):
    if n is None:
        return "—"
    if n >= 10000:
        s = f"{n/10000:.1f}".rstrip("0").rstrip(".")
        return f"{s}w"
    if n >= 1000:
        return f"{n:,}"
    return str(n)

# ---------- keyword mining ----------
# Segment the two-week Chinese titles to surface what topics are actually being made
# (中腰部 included — that layer is where the 选题 patterns show up, not just the hits).
import jieba
jieba.setLogLevel(60)

ENTITY_HINTS = """SK海力士 三星 英偉達 英伟达 輝達 台積電 美光 Nvidia MU Kimi K3 月之暗面 楊植麟 OpenAI Anthropic
長鑫 中芯 阿里巴巴 騰訊 美團 百度 小米 比亞迪 滙控 渣打 國泰 寧德時代 聯想 瀾起科技 智譜 SpaceX TVB
恒指 科指 港股 美股 A股 韓股 納指 日經 KOSPI 樓市 一手 息口 減息 加息 關稅 國家隊 港股通
施永青 許楨 熊麗萍 雷鼎鳴 蔡金強 洪灝 陸東 譚新強 李浩德 王良享 特朗普 習近平 巴菲特
AI泡沫 泡沫 股災 爆倉 熔斷 業績 財報 IPO ETF 比特幣 黃金 白銀 半導體 存儲 記憶體 機器人 具身智能
外星人 UFO 失業 求職 移民 退休 保險 基金 期權 槓桿""".split()
for w in ENTITY_HINTS:
    jieba.add_word(w)

STOP = set("""的 了 是 在 有 和 就 不 都 而 及 與 与 著 或 我們 你們 他們 什麼 怎麼 為何 如何 點解 點樣
可以 不能 已經 仍然 還是 但係 因為 所以 如果 究竟 到底 其實 真係 一定 唔會 唔係 有冇 係咪 定係
今集 今期 本周 今日 昨日 直播 節目 嘉賓 主持 分析 分享 講解 介紹 影片 完整 足本 全集 精華 重溫
一個 一次 一種 這個 那個 呢個 我哋 你哋 佢哋 大家 之後 之前 現在 未來 目前 最新 最近 以及 加上
part Part EP ep Ep""".split())

HOOKS = {
    "恐慌词": ["暴跌", "暴瀉", "崩盤", "股災", "爆倉", "熔斷", "危機", "警號", "恐慌", "血洗", "腰斬", "輸清光",
             "一頸血", "散水", "接火棒", "末日", "風暴", "災難", "慘遭", "殺到"],
    "悬念词": ["真相", "揭秘", "揭露", "拆解", "秘密", "內幕", "謎團", "曝光", "竟然", "原來", "背後", "不為人知",
             "點算", "邊個", "邊隻", "咩事", "會唔會"],
    "冲击词": ["震驚", "史上最", "首次", "突發", "驚人", "離奇", "癲", "狂", "爆升", "勁", "最強", "終極",
             "橫空出世", "王炸", "封神"],
    "利益词": ["黑馬", "必買", "抵買", "撈底", "翻倍", "十倍", "機會", "部署", "策略", "賺", "回報", "財自",
             "上車", "致富"],
}

# Column/series names carry no 选题 information — they say who made it, not what it's about.
SERIES_WORDS = set("""recap Recap RECAP KellyMarket 股壇 財經 懶人包 信箱 曾生 股動 萍台 講經 talk Talk
HOT 訪問 專訪 拆局 觀天下 楨觀 天下 得嫻 Vera podcast Podcast 系列 完整版""".split())
HOOK_ALL = {w for ws in HOOKS.values() for w in ws}

def mine_keywords(vids, topn=18):
    """Returns (topic_rows, hook_rows). Weighted by views so 带量的词 rank first.
    Hook words and column names are excluded here — they get their own table."""
    from collections import defaultdict
    agg = defaultdict(lambda: {"n": 0, "views": [], "best": None})
    for v in vids:
        seen = set()
        for w in jieba.cut(v["title"]):
            w = w.strip()
            if (len(w) < 2 or w in STOP or w in SERIES_WORDS or w in HOOK_ALL
                    or w.isdigit() or re.fullmatch(r"[a-zA-Z]{1,2}", w or "")):
                continue
            if w in seen:
                continue
            seen.add(w)
            a = agg[w]
            a["n"] += 1
            a["views"].append(v.get("view_count") or 0)
            if not a["best"] or (v.get("view_count") or 0) > (a["best"].get("view_count") or 0):
                a["best"] = v
    rows = [(w, a) for w, a in agg.items() if a["n"] >= 2]
    rows.sort(key=lambda r: (-sum(r[1]["views"]) / 1000, -r[1]["n"]))
    topics = rows[:topn]

    hooks = []
    for cat, words in HOOKS.items():
        hits = []
        for w in words:
            ms = [v for v in vids if w in v["title"]]
            if ms:
                hits.append((w, len(ms), max(ms, key=lambda x: x.get("view_count") or 0)))
        hits.sort(key=lambda h: -(h[2].get("view_count") or 0))
        if hits:
            hooks.append((cat, hits[:8]))
    return topics, hooks

def gap_reason(v):
    """Why a 'near' video missed, with exact gaps."""
    parts = []
    if (v.get("view_count") or 0) < 30000:
        parts.append(f"差 {30000 - v['view_count']:,} 播放")
    if (v.get("like_count") or 0) < 1000:
        parts.append(f"差 {1000 - (v['like_count'] or 0)} 个赞")
    if (v.get("comment_count") or 0) < 20:
        parts.append(f"差 {20 - (v['comment_count'] or 0)} 条评论")
    return "、".join(parts) if parts else ""

def tag_chips(v):
    n = notes.get(v["id"], {})
    return "".join(f'<span class="tag">{esc(t)}</span>' for t in n.get("tags", []))

def note_text(v):
    return notes.get(v["id"], {}).get("note", "")

def date_md(v):
    d = v["upload_date"]
    return f"{int(d[4:6])}.{int(d[6:])}"

def delta_badge(v):
    """Growth since last week's snapshot — the payoff of tracking week over week.
    Near-zero growth on a high-view video is itself a signal: paid reach stops dead
    once the buy ends, while organic hits keep compounding for 7-10 days."""
    p = prev_metrics.get(v["id"])
    if not p or v.get("_stale") or not p.get("view_count"):
        return ""
    d = (v.get("view_count") or 0) - p["view_count"]
    pct = d / p["view_count"] * 100
    if d < 0:
        # counts only go backwards when YouTube revises them or the two snapshots aren't a
        # week apart (e.g. a backfilled baseline) — noise, not a signal
        return ""
    if p["view_count"] >= 30000 and pct < 1:
        return f'<span class="m flat">较上期 <b>+{pct:.1f}%</b> 播放停滞</span>'
    if d < 1000:
        return ""
    return f'<span class="m grow">较上期 <b>+{fmt(d)}</b> 播放</span>'

def metrics_row(v):
    stale = '<span class="m stale">数据截至上期</span>' if v.get("_stale") else ""
    return (f'<span class="m"><b>{fmt(v["view_count"])}</b> 播放</span>'
            f'<span class="m"><b>{fmt(v["like_count"])}</b> 赞</span>'
            f'<span class="m"><b>{fmt(v["comment_count"])}</b> 评论</span>'
            f'<span class="m lpk"><b>{v["lpk"]}</b> 赞/千播</span>'
            f'{delta_badge(v)}{stale}')

def video_card(v, rank=None, hero=False):
    st_label, st_cls = STATUS_META[v["status"]]
    url = f'https://www.youtube.com/watch?v={v["id"]}'
    thumb = f'https://i.ytimg.com/vi/{v["id"]}/{"hq720" if hero else "mqdefault"}.jpg'
    fallback = f"this.onerror=null;this.src='https://i.ytimg.com/vi/{v['id']}/mqdefault.jpg'" if hero else ""
    note = note_text(v)
    reason = gap_reason(v) if v["status"] == "near" else ""
    lang_chip = f'<span class="chip lang">{v["lang"]}</span>' if v["lang"] != "粤语" else ""
    return f"""
    <article class="card {'hero' if hero else ''} st-{st_cls}">
      <a class="thumbwrap" href="{url}" target="_blank" rel="noopener">
        <img loading="lazy" src="{thumb}" alt="{esc(v['title'])}" {'onerror="' + fallback + '"' if fallback else ''}>
        {f'<span class="rank">{rank}</span>' if rank else ''}
      </a>
      <div class="cbody">
        <div class="chiprow">
          <span class="chip {st_cls}">{st_label}</span>{lang_chip}
          <span class="chip ghost">{esc(v["channel_name"])}</span>
          <span class="chip ghost">{date_md(v)}</span>
{f'          <span class="chip gap">{reason}</span>' if reason else ''}
        </div>
        <h3><a href="{url}" target="_blank" rel="noopener">{esc(v["title"])}</a></h3>
        <div class="metrics">{metrics_row(v)}</div>
        {f'<div class="tags">{tag_chips(v)}</div>' if tag_chips(v) else ''}
        {f'<p class="note">{rich(note)}</p>' if note else ''}
      </div>
    </article>"""

def compact_row(v):
    st_label, st_cls = STATUS_META[v["status"]]
    url = f'https://www.youtube.com/watch?v={v["id"]}'
    note = note_text(v)
    return f"""
    <div class="row st-{st_cls}">
      <span class="chip {st_cls} sm">{st_label}</span>
      <div class="rmain">
        <a href="{url}" target="_blank" rel="noopener">{esc(v["title"])}</a>
        <span class="rmeta">{esc(v["channel_name"])} · {date_md(v)} · {fmt(v["view_count"])} 播放 · {fmt(v["like_count"])} 赞 · {fmt(v["comment_count"])} 评论 · 赞/千播 {v["lpk"]}{" · 数据截至上期" if v.get("_stale") else ""}</span>
        {f'<div class="rdelta">{delta_badge(v)}</div>' if delta_badge(v) else ''}
        {f'<p class="note sm">{rich(note)}</p>' if note else ''}
      </div>
    </div>"""

# ---------- scatter svg ----------
def scatter_svg():
    pts = [v for v in CN if (v.get("view_count") or 0) >= 20000]
    W, H = 860, 430
    L, R, T, B = 64, 20, 18, 46
    x0 = math.log10(20000)
    x1 = math.log10(max(50000, max((v["view_count"] or 0) for v in pts) * 1.15)) if pts else math.log10(500000)
    y1 = max(50.0, max(v["lpk"] for v in pts) * 1.12) if pts else 72.0
    def X(v): return L + (math.log10(max(v, 20000)) - x0) / (x1 - x0) * (W - L - R)
    def Y(l): return T + (1 - min(l, y1) / y1) * (H - T - B)
    color = {"hit": "var(--c-hit)", "mid": "var(--c-mid)", "near": "var(--c-near)",
             "paid": "var(--c-paid)", "miss": "var(--c-miss)"}
    label_ids = cur.get("chart_labels", {})
    xt = [(t, lbl) for t, lbl in [(20000, "2w"), (30000, "3w"), (50000, "5w"), (100000, "10w"),
                                  (200000, "20w"), (500000, "50w")] if math.log10(t) <= x1 + 1e-9]
    gx = "".join(
        f'<line x1="{X(v)}" y1="{T}" x2="{X(v)}" y2="{H-B}" class="grid"/>'
        f'<text x="{X(v)}" y="{H-B+18}" class="tick" text-anchor="middle">{t}</text>'
        for v, t in xt)
    gy = "".join(
        f'<line x1="{L}" y1="{Y(l)}" x2="{W-R}" y2="{Y(l)}" class="grid"/>'
        f'<text x="{L-8}" y="{Y(l)+4}" class="tick" text-anchor="end">{l}</text>'
        for l in range(0, int(y1) + 1, 20))
    dots, labels, placed = [], [], []
    for v in pts:
        cx, cy = X(v["view_count"]), Y(v["lpk"])
        tip = f'{v["channel_name"]}｜{v["title"][:34]}｜{fmt(v["view_count"])}播放 · {fmt(v["like_count"])}赞 · {fmt(v["comment_count"])}评论 · 赞/千播{v["lpk"]}'
        dots.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="6.5" fill="{color[v["status"]]}" class="dot"><title>{esc(tip)}</title></circle>')
        if v["id"] in label_ids:
            anchor = "end" if cx > W - 130 else "start"
            dx = -10 if anchor == "end" else 10
            ly = cy - 9
            # flip below the dot when it would collide with a label already placed
            while any(abs(ly - py) < 13 and abs(cx - px) < 110 for px, py in placed):
                ly = cy + 18 if ly < cy else ly + 14
            placed.append((cx, ly))
            labels.append(f'<text x="{cx+dx:.1f}" y="{ly:.1f}" class="dlabel" text-anchor="{anchor}">{esc(label_ids[v["id"]])}</text>')
    return f"""
    <svg viewBox="0 0 {W} {H}" role="img" aria-label="播放量与互动率散点图">
      {gx}{gy}
      <line x1="{X(30000)}" y1="{T}" x2="{X(30000)}" y2="{H-B}" class="ref"/>
      <text x="{X(30000)+6}" y="{T+14}" class="reflabel">爆款播放门槛 3w</text>
      <line x1="{X(50000)}" y1="{T}" x2="{X(50000)}" y2="{H-B}" class="ref breakout"/>
      <text x="{X(50000)+6}" y="{T+31}" class="reflabel breakout">破圈观察线 5w</text>
      <line x1="{L}" y1="{Y(8)}" x2="{W-R}" y2="{Y(8)}" class="ref danger"/>
      <text x="{W-R-4}" y="{Y(8)-6}" class="reflabel danger" text-anchor="end">赞/千播 &lt; 8 → 投流红线</text>
      <line x1="{L}" y1="{H-B}" x2="{W-R}" y2="{H-B}" class="axis"/>
      {''.join(dots)}{''.join(labels)}
      <text x="{(L+W-R)/2}" y="{H-6}" class="tick" text-anchor="middle">播放量(对数刻度)→</text>
      <text x="14" y="{(T+H-B)/2}" class="tick" text-anchor="middle" transform="rotate(-90 14 {(T+H-B)/2})">赞/千播 →</text>
    </svg>"""

# ---------- sections ----------
hits_this = [v for v in cn_this if v["status"] == "hit"]
mid_this = [v for v in cn_this if v["status"] == "mid"]
near_this = [v for v in cn_this if v["status"] == "near"]
paid_this = [v for v in cn_this if v["status"] == "paid"]
paid_all = [v for v in CN if v["status"] == "paid"]
hits_prev = [v for v in cn_prev if v["status"] == "hit"]
rest_prev = [v for v in cn_prev if v["status"] not in ("hit", "paid")]

# Long-tail growth is a first-class signal: it distinguishes a durable hit from a
# launch-week spike and gives leaders one comparable number at the top of the report.
growth = []
for v in CN:
    p = prev_metrics.get(v["id"])
    if p and p.get("view_count") and not v.get("_stale"):
        delta = (v.get("view_count") or 0) - p["view_count"]
        if delta > 0:
            growth.append((delta, v))
longtail_delta, longtail_video = max(growth, default=(0, None), key=lambda x: x[0])

# Issues collected before the 中腰部 tier existed used a 2w fetch threshold, so their
# 1.5–2w band is simply missing — say so rather than let it read as "nobody made any".
_floor = min((v.get("view_count") or 0) for v in data["videos"]) if data["videos"] else 0
legacy_note = ('<b class="warn">本期采集门槛为 2w,1.5–2w 区间未覆盖,此层不完整。</b>'
               if _floor >= 18000 else "")

# keyword pool: two weeks of real Chinese content, paid excluded
KW_POOL = [v for v in CN if v["status"] != "paid"]
TOPICS, HOOK_ROWS = mine_keywords(KW_POOL)

tldr_html = "".join(
    f'<div class="tcard"><div class="tnum">{i+1}</div><div><h4>{esc(t["t"])}</h4><p>{rich(t["d"])}</p></div></div>'
    for i, t in enumerate(cur.get("tldr", [])))

brief = cur.get("brief", {})
brief_verdict = brief.get(
    "verdict",
    f"本周录得 {len(hits_this)} 条自然爆款、{len(paid_this)} 条疑似投流；先看真实增长，再看表面播放。",
)
brief_focus = brief.get(
    "focus",
    "下周优先从已经被数据验证、但粤语区仍未充分供给的角度里选一个做小成本测试。",
)
# Newer issues carry a one-line conclusion plus what it means for each part of the team;
# evidence tags belong in the sections below, not in the brief.
def _plain(t):
    return re.sub(r"【[^】]{2,4}】", "", t or "").strip()
brief_head = _plain(brief.get("headline", ""))
so_what = brief.get("so_what", [])
if brief_head:
    _items = "".join("<li><b>" + esc(x.get("to", "")) + "</b><span>" + esc(_plain(x.get("say", ""))) + "</span></li>"
                     for x in so_what)
    verdict_inner = f'<h3>{esc(brief_head)}</h3>' + (f'<ul class="sowhat">{_items}</ul>' if so_what else "")
else:
    verdict_inner = f"<h3>{esc(brief_verdict)}</h3>\n    <p>{esc(brief_focus)}</p>"

# 上期判断复盘: last issue's calls, checked against this week's data
STATUS_CLS = {"成立": "ok", "不成立": "bad", "待看": "wait", "部分成立": "part"}
review = cur.get("review", [])
review_html = "".join(f"""
  <div class="rv"><span class="rvst {STATUS_CLS.get(r.get('status'), 'wait')}">{esc(r.get('status', '待看'))}</span>
    <div><h4>{esc(r.get('claim', ''))}</h4><p>{rich(r.get('evidence', ''))}</p></div></div>""" for r in review)
review_section = f"""
<section id="review">
  <h2>上期判断复盘<span class="cnt">说过的话要回头对账</span></h2>
  <p class="secdesc">上一期给出的判断和建议,用本周数据逐条验证。成立的继续用,不成立的明确撤回——周报的可信度来自这里。</p>
  <div class="rvlist">{review_html}</div>
</section>""" if review else ""

# 新节目追踪: new shows/formats followed episode by episode until they settle
shows = cur.get("shows", [])
def _show_card(sh):
    eps = "".join(f'<span class="ep"><b>{esc(e.get("ep", ""))}</b>{esc(e.get("v", ""))}</span>' for e in sh.get("eps", []))
    return f"""
  <div class="show"><div class="showhead"><h4>{esc(sh.get('name', ''))}</h4><span class="chip ghost">{esc(sh.get('channel', ''))}</span>
    <span class="showst">{esc(sh.get('status', ''))}</span></div>
    <div class="eps">{eps}</div><p>{rich(sh.get('note', ''))}</p></div>"""
shows_section = f"""
<section id="shows">
  <h2>新节目追踪<span class="cnt">{len(shows)} 档</span></h2>
  <p class="secdesc">同行新开的节目和新形态,逐集跟到稳定为止:第一集爆不算数,看第二、三集守不守得住。</p>
  <div class="showgrid">{''.join(_show_card(sh) for sh in shows)}</div>
</section>""" if shows else ""

# 英文区选题雷达: what the English shows are on, and how a Cantonese team would take it
en_radar = cur.get("en_radar", [])
en_radar_html = "".join(f"""
  <div class="er"><div class="erhead"><h4>{esc(r.get('trend', ''))}</h4><span class="erst">{esc(r.get('status', ''))}</span></div>
    <p class="erev">{rich(r.get('evidence', ''))}</p>
    <p class="erang"><b>粤语区怎么接</b>{rich(r.get('angle', ''))}</p></div>""" for r in en_radar)
EN_CHANNELS = [c["channel"] for c in data["channels"] if c.get("lang") == "英语" and not c.get("error")]

# 访谈栏目雷达: interviews.py 按播放列表盯同行访谈栏目,补上「不在频道名单」「上线两周后还在涨」这两类漏网。
# 公开文件里只有同行栏目;本期没跑雷达就整块不出现。
iv_path = ROOT / "data" / "interviews" / f"{WEEK}.json"
iv = json.loads(iv_path.read_text()) if iv_path.exists() else None
iv_section = ""
if iv:
    _ivs = ROOT / "data" / "interviews" / "episodes.json"
    iv_store = json.loads(_ivs.read_text()) if _ivs.exists() else {}
    KIND_CHIP = {"人物": "hit", "行情": "ghost", "混合": "miss"}
    def _kind(k):
        return f'<span class="chip {KIND_CHIP.get(k, "ghost")}">{esc(k)}</span>'
    def _ivlink(i, title, n=64):
        t = title or iv_store.get(i, {}).get("title") or i
        return f'<a href="https://www.youtube.com/watch?v={esc(i)}" target="_blank" rel="noopener">{esc(t[:n])}{"…" if len(t) > n else ""}</a>'
    _new_rows = "".join(f"""<tr><td class="dim">{esc(e["channel"])}·{esc(e["series"])}</td><td>{_kind(e["kind"])}</td>
      <td>{_ivlink(e["id"], e.get("title"))}</td><td class="num">{fmt(e["views"])}</td><td class="num">{fmt(e.get("likes"))}</td>
      <td class="num">{fmt(e.get("comments"))}</td><td>{'<span class="chip paid">疑似投流</span>' if e.get("paid") else ""}</td></tr>"""
                        for e in iv.get("new", []))
    _slow_rows = "".join(f"""<tr><td class="dim">{esc(e["channel"])}·{esc(e["series"])}</td><td>{_kind(e["kind"])}</td>
      <td>{_ivlink(e["id"], e.get("title"))}</td><td class="num">{e["age"]} 天</td><td class="num m grow"><b>+{fmt(e["gain"])}</b></td>
      <td class="num">{fmt(e["views"])}</td></tr>""" for e in iv.get("slow_burn", [])[:12])
    _slow_empty = ("本期是雷达第一期,还没有上周的数可以相减,下周起出数。" if not iv.get("prev")
                   else "本周没有上线满两周、还在明显上涨的访谈。")
    def _per_series(g):   # 每档栏目只留这位嘉宾播放最高的一集,才看得出「不同台不同切法」
        best = {}
        for x in g["eps"]:
            k = (x["channel"], x["series"])
            if k not in best or (x["views"] or 0) > (best[k]["views"] or 0):
                best[k] = x
        return {**g, "eps": sorted(best.values(), key=lambda x: -(x["views"] or 0))}
    _same = sorted((_per_series(g) for g in iv.get("same_guest", [])), key=lambda g: -max(x["views"] or 0 for x in g["eps"]))
    _same_rows = "".join(f"""<tr><td><b>{esc(g["guest"])}</b></td><td class="notecell">{"<br>".join(
        f'{esc(x["channel"])}·{esc(x["series"])} {_kind(x["kind"])} {_ivlink(x["id"], None, 40)} <b>{fmt(x["views"])}</b>'
        for x in g["eps"][:4])}</td></tr>""" for g in _same[:10])
    _same_more = f'<p class="dim" style="margin-top:6px;font-size:12.5px">共 {len(_same)} 位,只列单集播放最高的 10 位。</p>' if len(_same) > 10 else ""
    _ser_rows = "".join(f"""<tr><td>{esc(t["channel"])}·{esc(t["series"])}</td><td>{_kind(t["kind"])}</td>
      <td class="num">{t["eps_90d"] or "·"}</td><td class="num">{fmt(t["median_90d"]) if t["median_90d"] else "·"}</td>
      <td class="num">{(str(int(t["cadence_days"])) + " 天") if t.get("cadence_days") and t["eps_90d"] else "停更" if not t["eps_90d"] else "·"}</td>
      <td class="num{" paidnum" if (t.get("paid_share_90d") or 0) >= 0.5 else ""}">{f'{t["paid_n_90d"]}/{t["judged_n_90d"]} 集' if t.get("judged_n_90d") else "·"}</td>
      <td class="notecell">{(_ivlink(t["best_90d"], None, 44) + " <b>" + fmt(iv["views"].get(t["best_90d"])) + "</b>") if t.get("best_90d") else "近 90 天没有新集"}</td></tr>"""
                        for t in sorted(iv.get("series", []), key=lambda t: -(t["median_90d"] or 0)))
    _iv_note = f'<div class="verdict" style="margin-bottom:16px"><span class="label">本周看点</span><p>{rich(cur["interviews"])}</p></div>' if cur.get("interviews") else ""
    _iv_err = f'<p class="excl">⚠ 本周没抓到:{esc("、".join(iv["errors"]))}</p>' if iv.get("errors") else ""
    iv_section = f"""
<section id="interviews">
  <h2>访谈栏目雷达<span class="cnt">{len(iv.get("series", []))} 档同行访谈 · 本周新集 {len(iv.get("new", []))} 集</span></h2>
  <p class="secdesc">上面的榜单按频道抓,会漏两类访谈:<b>不在频道名单里的台</b>,和<b>上线两周后还在涨的集</b>。这里按栏目片单直接盯。「形态」按栏目整体分:人物=人生经历、财富观为主;行情=市况和个股观点为主。</p>
  {_iv_note}
  <h3 class="ivh">本周新集</h3>
  <div class="tblwrap"><table class="ivt">
    <thead><tr><th>栏目</th><th>形态</th><th>标题</th><th class="num">播放</th><th class="num">赞</th><th class="num">评论</th><th></th></tr></thead>
    <tbody>{_new_rows or '<tr><td colspan="7" class="dim">本周这些栏目都没有出新集。</td></tr>'}</tbody></table></div>
  <h3 class="ivh">慢热榜<span class="cnt">上线满两周,一周还涨 1 万以上(或涨 15% 以上)</span></h3>
  <div class="tblwrap"><table class="ivt">
    <thead><tr><th>栏目</th><th>形态</th><th>标题</th><th class="num">已上线</th><th class="num">本周涨了</th><th class="num">现在播放</th></tr></thead>
    <tbody>{_slow_rows or f'<tr><td colspan="6" class="dim">{_slow_empty}</td></tr>'}</tbody></table></div>
  <h3 class="ivh">同一嘉宾,不同台不同切法<span class="cnt">一年内上过至少两档栏目</span></h3>
  <div class="tblwrap"><table class="ivt">
    <thead><tr><th>嘉宾</th><th>每档栏目里这位嘉宾播放最高的一集</th></tr></thead>
    <tbody>{_same_rows or '<tr><td colspan="2" class="dim">本期没有对得上的嘉宾。</td></tr>'}</tbody></table></div>
  {_same_more}
  <h3 class="ivh">栏目总表<span class="cnt">近 90 天,按每集播放的中间水平排</span></h3>
  <div class="tblwrap"><table class="ivt">
    <thead><tr><th>栏目</th><th>形态</th><th class="num">集数</th><th class="num">每集播放(中间水平)</th><th class="num">更新间隔</th><th class="num">疑似投流(有数据的集)</th><th>播放最高的一集</th></tr></thead>
    <tbody>{_ser_rows}</tbody></table></div>
  {_iv_err}
</section>"""

longtail_value = f"+{fmt(longtail_delta)}" if longtail_delta else "—"
longtail_desc = (f"{esc(longtail_video['channel_name'])} 单条周增量" if longtail_video else "暂无可比基线")
stats_html = f"""
  <div class="stat"><b>{len(hits_this)}</b><span>自然爆款</span><small>三项全达标</small></div>
  <div class="stat paidstat"><b>{len(paid_this)}</b><span>疑似投流</span><small>本周新增内容</small></div>
  <div class="stat"><b>{len(mid_this) + len(near_this)}</b><span>可测试样本</span><small>中腰部 + 差一口气</small></div>
  <div class="stat growthstat"><b>{longtail_value}</b><span>长尾冠军</span><small>{longtail_desc}</small></div>"""

by_id = {v["id"]: v for v in data["videos"]}

def action_sources(action):
    links = []
    for vid in action.get("vids", []):
        v = by_id.get(vid)
        if not v:
            continue
        links.append(
            f'<a href="https://www.youtube.com/watch?v={v["id"]}" target="_blank" rel="noopener">'
            f'{esc(v["channel_name"])} · {fmt(v.get("view_count"))}</a>'
        )
    return "".join(links)

actions = cur.get("actions", [])
def action_card(a):
    # Newer issues: a one-line `do` is the card; the long `why` folds away for whoever
    # wants to check the reasoning. Older issues without `do` render as before.
    if a.get("do"):
        body = (f'<p class="do">{esc(a["do"])}</p>'
                + (f'<details class="why"><summary>为什么</summary><p>{rich(a.get("why", ""))}</p></details>' if a.get("why") else ""))
    else:
        body = f'<p>{esc(a.get("why", ""))}</p>'
    src = action_sources(a)
    return f"""
  <article class="action">
    <div class="actionmeta"><span class="priority">{esc(a.get("priority", "建议"))}</span><span>{esc(a.get("role", "运营"))}</span></div>
    <h3>{esc(a.get("title", ""))}</h3>
    {body}
    {f'<div class="proof"><b>参考</b>{src}</div>' if src else ''}
  </article>"""
actions_html = "".join(action_card(a) for a in actions)

# 按节目形态借鉴: what competitors' live / interview / short-video formats did this week,
# and what a team running each format can take from it
formats = cur.get("formats", [])
def _fmt_card(f):
    seen = "".join(f"<li>{rich(x)}</li>" for x in f.get("seen", []))
    moves = "".join(f"<li>{esc(x)}</li>" for x in f.get("moves", []))
    src = action_sources(f)
    return f"""
  <article class="fmt"><div class="fmthead"><span class="fmttag">{esc(f.get('tag', ''))}</span><h3>{esc(f.get('name', ''))}</h3></div>
    <h4>本周看到</h4><ul class="seen">{seen}</ul>
    <h4>可以借的做法</h4><ul class="moves">{moves}</ul>
    {f'<div class="proof"><b>参考</b>{src}</div>' if src else ''}
  </article>"""
formats_section = f"""
<section id="formats">
  <h2>三类节目怎么借<span class="cnt">直播 · 访谈 · 短片/动画</span></h2>
  <p class="secdesc">按节目形态拆本周竞品:每类先看别人做了什么、数据怎样,再落到可以照做的动作。</p>
  <div class="fmtgrid">{''.join(_fmt_card(f) for f in formats)}</div>
</section>""" if formats else ""

# ---- 2026-12 改版:汇报→决策→落地 ----
# 本周要拍板: the 2-3 calls the weekly meeting has to make, each with a recommendation,
# the evidence, what skipping it costs, and how next week's review will check it.
decisions = cur.get("decisions", [])
def _dec_card(i, d):
    why = "".join(f"<li>{rich(_plain(x))}</li>" for x in d.get("why", []))
    return f"""
  <article class="dec"><div class="decno">{i}</div><div class="decbody">
    <h3>{esc(d.get('q', ''))}</h3>
    <p class="rec"><span class="rectag">建议</span>{rich(d.get('rec', ''))}</p>
    {f'<ul class="decwhy">{why}</ul>' if why else ''}
    <dl class="decmeta">
      {f'<div><dt>不做的代价</dt><dd>{esc(d.get("cost", ""))}</dd></div>' if d.get('cost') else ''}
      {f'<div><dt>怎么算成</dt><dd>{esc(d.get("check", ""))}</dd></div>' if d.get('check') else ''}
    </dl>
    {f'<div class="proof"><b>参考</b>{action_sources(d)}</div>' if action_sources(d) else ''}
  </div></article>"""
decisions_section = f"""
<section id="decide">
  <h2>本周要拍板<span class="cnt">周会只讨论这几件</span></h2>
  <p class="secdesc">每件给出建议和依据;不同意就改建议,但要当场定下做不做、谁来做。下期「上期复盘」按「怎么算成」检查。</p>
  <div class="decgrid">{''.join(_dec_card(i + 1, d) for i, d in enumerate(decisions))}</div>
</section>""" if decisions else ""

# 爆款拆解: why each of this week's top hits worked, broken into reusable parts,
# and which of our lines can borrow it. Formula keys are free-form (选题/钩子/包装/形式).
teardowns = cur.get("teardowns", [])
def _td_card(t):
    v = by_id.get(t.get("vid"), {})
    thumb = f'https://i.ytimg.com/vi/{v["id"]}/mqdefault.jpg' if v else ""
    stats = (f'{esc(v.get("channel_name", ""))} · {fmt(v.get("view_count"))} 播放 · 赞/千播 {lpk(v):.0f} · '
             f'{fmt(v.get("comment_count"))} 评论 · {round((v.get("duration") or 0) / 60)} 分钟') if v else ""
    parts = "".join(f"<div><dt>{esc(k)}</dt><dd>{esc(x)}</dd></div>" for k, x in t.get("formula", {}).items())
    return f"""
  <article class="td">
    <a class="tdthumb" href="https://www.youtube.com/watch?v={esc(t.get('vid'))}" target="_blank" rel="noopener">{f'<img src="{thumb}" alt="" loading="lazy">' if thumb else ''}</a>
    <div class="tdbody">
      <h3><a href="https://www.youtube.com/watch?v={esc(t.get('vid'))}" target="_blank" rel="noopener">{esc((v.get('title') or t.get('title', ''))[:60])}</a></h3>
      <div class="tdstats">{stats}</div>
      <p class="tdwhy"><b>为什么爆</b>{rich(t.get('why', ''))}</p>
      <dl class="tdparts">{parts}</dl>
      <p class="tduse"><span class="fmttag">{esc(t.get('line', ''))}</span>{rich(t.get('borrow', ''))}</p>
    </div>
  </article>"""
teardowns_section = f"""
<section id="teardown">
  <h2>爆款拆解<span class="cnt">拆成能照做的零件</span></h2>
  <p class="secdesc">本周最值得学的几条:先说为什么爆,再拆成选题、钩子、包装、形式,最后落到我们哪条节目线怎么用。「为什么爆」是推断,看不到对方后台。</p>
  <div class="tdlist">{''.join(_td_card(t) for t in teardowns)}</div>
</section>""" if teardowns else ""

# 已验证打法库: rules that held across weeks, kept in playbook.json and updated each issue.
# Only the latest issue shows it, so old pages don't pick up conclusions drawn later.
try:
    PLAYBOOK = json.loads((ROOT / "playbook.json").read_text())
except (OSError, ValueError):
    PLAYBOOK = {}
_latest = max(p.stem for p in (ROOT / "data").glob("20*-W*.json"))
_ST = {"已验证": "ok", "季节性": "ok", "观察中": "watch", "在衰减": "watch", "已撤回": "dead"}
def _pb_row(r):
    ev = "".join(f"<li>{esc(x)}</li>" for x in r.get("evidence", []))
    new = '<span class="pbnew">本周更新</span>' if r.get("updated") == WEEK else ""
    return f"""<tr class="{_ST.get(r.get('status'), 'watch')}">
      <td><b>{esc(r.get('name', ''))}</b>{new}<div class="pbrule">{esc(r.get('rule', ''))}</div></td>
      <td><span class="pbst {_ST.get(r.get('status'), 'watch')}">{esc(r.get('status', ''))}</span><div class="pbn">{esc(r.get('n', ''))}</div></td>
      <td><details><summary>{len(r.get('evidence', []))} 条证据</summary><ul>{ev}</ul></details></td>
      <td>{esc(r.get('use', ''))}</td></tr>"""
playbook_section = f"""
<section id="playbook">
  <h2>已验证打法库<span class="cnt">跨周累积 · {sum(1 for r in PLAYBOOK.get('rules', []) if r.get('status') in ('已验证', '季节性'))} 条已验证</span></h2>
  <p class="secdesc">单周的爆款可能是运气;同一个打法在不同频道、不同周反复成立,才值得写进我们的节目规范。每期用新数据更新状态,不成立的标「已撤回」留着当教训。</p>
  <div class="tblwrap"><table class="pb">
    <thead><tr><th>打法</th><th>状态</th><th>证据</th><th>我们怎么用</th></tr></thead>
    <tbody>{''.join(_pb_row(r) for r in PLAYBOOK.get('rules', []))}</tbody>
  </table></div>
</section>""" if PLAYBOOK.get("rules") and WEEK == _latest else ""

# 周会版: plain text of the brief, decisions and teardowns for pasting into the meeting chat.
def _meeting_text():
    L = [f"【粤语财经爆款周报 {cur.get('label', WEEK)}】{cur.get('range', '')}", "", "一句话:" + _plain(brief.get("headline", ""))]
    for x in brief.get("so_what", []):
        L.append(f"· {x.get('to', '')}:{_plain(x.get('say', ''))}")
    if decisions:
        L += ["", "要拍板:"]
        L += [f"{i + 1}. {d.get('q', '')} 建议:{re.sub(r'[*]', '', d.get('rec', ''))}" for i, d in enumerate(decisions)]
    if teardowns:
        L += ["", "爆款拆解:"]
        for t in teardowns:
            v = by_id.get(t.get("vid"), {})
            L.append(f"· {v.get('channel_name', '')} {fmt(v.get('view_count'))}:{re.sub(r'[*]', '', t.get('why', ''))} → {t.get('line', '')}:{re.sub(r'[*]', '', t.get('borrow', ''))}")
    L += ["", "全文:https://timye9527.github.io/finance-hits/weeks/" + WEEK + ".html"]
    return "\n".join(L)
COPY_JS = '''<script>
document.addEventListener("click", function (e) {
  var b = e.target.closest && e.target.closest(".copybtn"); if (!b) return;
  var t = b.getAttribute("data-text"), done = function () { b.textContent = "已复制"; b.classList.add("done"); setTimeout(function () { b.textContent = "复制周会版"; b.classList.remove("done"); }, 1800); };
  if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(t).then(done, fallback); else fallback();
  function fallback() { var a = document.createElement("textarea"); a.value = t; document.body.appendChild(a); a.select(); try { document.execCommand("copy"); done(); } catch (x) {} a.remove(); }
});
</script>
'''
meeting_btn = (f'<button class="copybtn" type="button" data-text="{esc(_meeting_text())}">复制周会版</button>'
               if brief.get("headline") and (decisions or teardowns) else "")

# 题材空位提醒: topics already hot elsewhere that no Cantonese channel has done in full
gaps = cur.get("gaps", [])
gaps_html = "".join(f"""<tr><td class="kw">{esc(g.get('topic', ''))}</td><td>{esc(g.get('hot', ''))}</td>
  <td><span class="gapst {'open' if g.get('open', True) else 'closed'}">{esc(g.get('status', ''))}</span></td><td>{esc(g.get('move', ''))}</td></tr>""" for g in gaps)
gaps_section = f"""
<section id="gaps">
  <h2>题材空位提醒<span class="cnt">别处已热、粤语区还没人整集做</span></h2>
  <div class="tblwrap"><table>
    <thead><tr><th>题材</th><th>哪里已经热</th><th>粤语区</th><th>建议</th></tr></thead>
    <tbody>{gaps_html}</tbody>
  </table></div>
</section>""" if gaps else ""

hero_html = "".join(video_card(v, rank=i + 1, hero=(i == 0)) for i, v in enumerate(hits_this))
mid_html = "".join(compact_row(v) for v in sort_v(mid_this))
near_html = "".join(video_card(v) for v in near_this)

def kw_rows(topics):
    out = []
    for w, a in topics:
        b = a["best"]
        tot = sum(a["views"])
        out.append(f"""<tr>
          <td class="kw">{esc(w)}</td>
          <td class="num">{a["n"]}</td>
          <td class="num">{fmt(tot)}</td>
          <td class="num">{fmt(tot // a["n"])}</td>
          <td><a href="https://www.youtube.com/watch?v={b["id"]}" target="_blank" rel="noopener">{esc(b["title"][:38])}</a>
              <span class="kwsrc">{esc(b["channel_name"])} · {fmt(b["view_count"])}</span></td></tr>""")
    return "".join(out)

hook_html = "".join(f"""
  <div class="hookcard"><h4>{esc(cat)}</h4>
    <div class="hooklist">{''.join(
      f'<span class="hk"><b>{esc(w)}</b><i>{n}条</i><em>最高 {fmt(b["view_count"])}</em></span>'
      for w, n, b in hits)}</div>
  </div>""" for cat, hits in HOOK_ROWS)
paid_html = "".join(compact_row(v) for v in sort_v(paid_all))
prev_html = "".join(video_card(v, rank=i + 1) for i, v in enumerate(hits_prev))
prev_rest_html = "".join(compact_row(v) for v in rest_prev)
en_html = "".join(compact_row(v) for v in en_all)

themes_html = "".join(f"""
  <div class="theme">
    <div class="thead"><h4>{esc(t["name"])}</h4>
      <span class="chip ghost">双周 {len(t["vids"])} 条</span>
      <span class="chip emo">{esc(t["emotion"])}</span></div>
    <p>{rich(t["note"])}</p>
  </div>""" for t in cur.get("themes", []))

patterns_html = "".join(f"""
  <div class="pat"><h4>{i+1}. {esc(p["name"])}</h4><p>{esc(p["desc"])}</p>
    <div class="ex">{''.join(f'<span>「{esc(e)}」</span>' for e in p["examples"])}</div>
  </div>""" for i, p in enumerate(cur.get("patterns", [])))

# channel table
ch_notes = cur.get("channel_notes", {})
by_ch = {}
for v in CN + EN:
    by_ch.setdefault(v["channel_name"], []).append(v)
CAT_ORDER = ["直接竞品", "财经APP", "中文财经顶流", "财经垂类(主持类)", "自媒体",
             "英文Podcast顶流", "英文·财经市场", "英文·商业人物", "英文·科技AI"]
rows = []
for c in sorted(data["channels"], key=lambda c: (CAT_ORDER.index(c.get("cat")) if c.get("cat") in CAT_ORDER else 99, -(c.get("subs") or 0))):
    if c.get("error"):
        continue
    vs = by_ch.get(c["channel"], [])
    h_this = sum(1 for v in vs if v["status"] == "hit" and v["week"] == "this")
    h_prev = sum(1 for v in vs if v["status"] == "hit" and v["week"] == "prev")
    p_this = sum(1 for v in vs if v["status"] == "paid" and v["week"] == "this")
    natural = [v for v in vs if v["status"] != "paid"]
    mx = max((v["view_count"] or 0) for v in natural) if natural else 0
    note = ch_notes.get(c["channel"], "")
    rows.append(f"""<tr>
      <td class="dim">{esc(c["cat"])}</td>
      <td><a href="https://www.youtube.com/@{c["handle"]}" target="_blank" rel="noopener">{esc(c["channel"])}</a></td>
      <td class="num">{fmt(c.get("subs"))}</td>
      <td class="num">{h_this or "·"}</td>
      <td class="num">{h_prev or "·"}</td>
      <td class="num paidnum">{p_this or "·"}</td>
      <td class="num">{fmt(mx) if mx else "·"}</td>
      <td class="notecell">{esc(note)}</td></tr>""")
# The "don't trust raw views" line quotes a real row from THIS issue; a hardcoded
# example goes stale the moment the panel changes.
_pe = max(paid_all, key=lambda v: v.get("view_count") or 0, default=None)
paid_example = (f'单看播放会被投流骗:本期 {fmt(_pe["view_count"])} 播放的那条只有 {fmt(_pe["like_count"])} 个赞。'
                if _pe else "单看播放会被投流骗,所以点赞和评论必须同时达标。")

excluded_html = "".join(f'<p class="excl">⚠ {esc(e["name"])}:{esc(e["reason"])}</p>' for e in cur.get("excluded", []))

try:
    gen_date = datetime.datetime.fromisoformat(data.get("generated", "")).strftime("%Y.%m.%d")
except (TypeError, ValueError):
    gen_date = datetime.date.today().strftime("%Y.%m.%d")

# week switcher — __NAV__ is filled per output location (root vs weeks/)
all_weeks = sorted((p.stem for p in (ROOT / "data").glob("*.json")), reverse=True)

def week_stats(w):
    """Each issue's own date range + hit count, as counted when that issue was built."""
    yr, wn = w.split("-W")
    mon = datetime.date.fromisocalendar(int(yr), int(wn), 1).strftime("%Y%m%d")
    d = json.loads((ROOT / "data" / f"{w}.json").read_text())
    cp = ROOT / "curation" / f"{w}.json"
    rng = json.loads(cp.read_text()).get("range", "") if cp.exists() else ""
    n = sum(1 for v in d["videos"]
            if v["upload_date"] >= mon and v.get("lang") in ("粤语", "普通话") and classify(v) == "hit")
    return rng, n

WEEK_STATS = {w: week_stats(w) for w in all_weeks}

def nav(prefix):
    if len(all_weeks) < 2:
        return ""
    items = []
    for i, w in enumerate(all_weeks):
        rng, n = WEEK_STATS[w]
        cur_cls = " cur" if w == WEEK else ""
        tag = '<span class="wknew">最新</span>' if i == 0 else ""
        inner = (f'<b>{w.split("-W")[1].lstrip("0")} 周{tag}</b>'
                 f'<span class="wkr">{esc(rng.replace("2026.", ""))}</span>'
                 f'<span class="wkh">{n} 条爆款</span>')
        items.append(f'<span class="wk{cur_cls}">{inner}</span>' if w == WEEK
                     else f'<a class="wk" href="{prefix}{w}.html">{inner}</a>')
    return f'<nav class="weeks"><span class="wklab">期数</span>{"".join(items)}</nav>'

action_jump = '<a href="#actions">下周动作</a>' if actions else ""
actions_section = f"""
<section id="actions">
  <h2>下周行动板<span class="cnt">把洞察直接交给选题、包装与剪辑</span></h2>
  <p class="secdesc">每条一句话说做什么;理由点「为什么」展开。周会只决定做不做、谁来做。</p>
  <div class="actiongrid">{actions_html}</div>
</section>""" if actions else ""

page = f"""<!doctype html>
<html lang="zh-Hans">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>粤语财经爆款周报 · {esc(cur.get("label", WEEK))}</title>
<meta name="description" content="每周追踪粤语财经频道的真实爆款、投流信号、选题机会与可执行建议。">
<meta property="og:title" content="粤语财经爆款周报 · {esc(cur.get("label", WEEK))}">
<meta property="og:description" content="真实爆款、投流信号、选题机会与下周行动，一页完成复盘。">
<meta property="og:type" content="website">
<meta property="og:image" content="https://timye9527.github.io/finance-hits/og.png">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="粤语财经爆款周报 · {esc(cur.get("label", WEEK))}">
<meta name="twitter:description" content="真实爆款、投流信号、选题机会与下周行动，一页完成复盘。">
<meta name="twitter:image" content="https://timye9527.github.io/finance-hits/og.png">
<style>
:root {{
  color-scheme: light dark;
  --bg: #f9f9f7; --surface: #fcfcfb; --ink: #0b0b0b; --ink2: #52514e; --muted: #898781;
  --grid: #e1e0d9; --axisc: #c3c2b7; --border: rgba(11,11,11,.10);
  --c-hit: #2a78d6; --c-near: #eda100; --c-paid: #e34948; --c-miss: #898781; --c-good: #006300; --c-mid: #4a3aa7;
  --mid-bg: rgba(74,58,167,.10);
  --hit-bg: rgba(42,120,214,.09); --near-bg: rgba(237,161,0,.12); --paid-bg: rgba(227,73,72,.09);
}}
@media (prefers-color-scheme: dark) {{
  :root {{
    --bg: #0d0d0d; --surface: #1a1a19; --ink: #fff; --ink2: #c3c2b7; --muted: #898781;
    --grid: #2c2c2a; --axisc: #383835; --border: rgba(255,255,255,.10);
    --c-hit: #3987e5; --c-near: #c98500; --c-paid: #e66767; --c-good: #0ca30c; --c-mid: #9085e9;
    --mid-bg: rgba(144,133,233,.15);
    --hit-bg: rgba(57,135,229,.14); --near-bg: rgba(201,133,0,.16); --paid-bg: rgba(230,103,103,.13);
  }}
}}
* {{ box-sizing: border-box; margin: 0; }}
body {{ background: var(--bg); color: var(--ink); font: 15px/1.65 system-ui, -apple-system, "PingFang SC", "Segoe UI", sans-serif; }}
a {{ color: inherit; }}
a:focus-visible, summary:focus-visible {{ outline: 3px solid color-mix(in srgb, var(--c-hit) 45%, transparent); outline-offset: 3px; border-radius: 4px; }}
.wrap {{ max-width: 1100px; margin: 0 auto; padding: 28px 20px 80px; }}
header.top {{ padding: 34px 0 10px; }}
.ownlink {{ margin-left: 12px; font-weight: 600; letter-spacing: 0; font-size: 12.5px; color: var(--ink2); text-decoration: none; border-bottom: 1px dashed var(--muted); }}
.ownlink:hover {{ color: var(--c-hit); }}
.kicker {{ color: var(--c-hit); font-weight: 700; letter-spacing: .12em; font-size: 13px; }}
h1 {{ font-size: 34px; line-height: 1.25; margin: 6px 0 10px; }}
.sub {{ color: var(--ink2); max-width: 72ch; }}
.badges {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 16px; }}
.badge {{ background: var(--surface); border: 1px solid var(--border); border-radius: 999px; padding: 5px 14px; font-size: 13px; color: var(--ink2); }}
.badge b {{ color: var(--ink); }}
.weeks {{ margin-top: 22px; display: flex; gap: 10px; align-items: stretch; overflow-x: auto; padding-bottom: 4px; }}
.wklab {{ align-self: center; font-size: 12px; color: var(--muted); letter-spacing: .1em; flex: 0 0 auto; padding-right: 2px; }}
.wk {{ flex: 0 0 auto; display: flex; flex-direction: column; gap: 2px; min-width: 132px;
      background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
      padding: 10px 14px; text-decoration: none; color: var(--ink2); transition: border-color .12s, transform .12s; }}
.wk b {{ font-size: 15px; color: var(--ink); display: flex; align-items: center; gap: 6px; }}
.wkr {{ font-size: 12.5px; color: var(--muted); font-variant-numeric: tabular-nums; }}
.wkh {{ font-size: 12.5px; color: var(--ink2); }}
.wknew {{ font-size: 10px; font-weight: 700; letter-spacing: .05em; color: var(--c-hit);
         background: var(--hit-bg); border-radius: 4px; padding: 1px 5px; }}
.wk.cur {{ border-color: var(--c-hit); box-shadow: inset 0 0 0 1px var(--c-hit); }}
.wk.cur b {{ color: var(--c-hit); }}
a.wk:hover {{ border-color: var(--c-hit); transform: translateY(-1px); }}
.jumpbar {{ position: sticky; top: 0; z-index: 10; margin: 18px -20px 0; padding: 9px 20px;
            background: color-mix(in srgb, var(--bg) 88%, transparent); backdrop-filter: blur(14px);
            border-top: 1px solid var(--border); border-bottom: 1px solid var(--border); }}
.jumpnav {{ display: flex; gap: 6px; overflow-x: auto; scrollbar-width: none; }}
.jumpnav::-webkit-scrollbar {{ display: none; }}
.jumpnav a {{ flex: 0 0 auto; text-decoration: none; color: var(--ink2); font-size: 12.5px; font-weight: 650;
              padding: 5px 10px; border-radius: 999px; }}
.jumpnav a:hover {{ color: var(--c-hit); background: var(--hit-bg); }}
section {{ scroll-margin-top: 58px; }}
h2 {{ font-size: 22px; margin: 54px 0 6px; }}
h2 .cnt {{ color: var(--muted); font-weight: 400; font-size: 15px; margin-left: 8px; }}
.secdesc {{ color: var(--ink2); margin-bottom: 18px; max-width: 78ch; font-size: 14px; }}
/* executive brief */
.brief {{ scroll-margin-top: 58px; }}
.brief h2 {{ margin-top: 34px; }}
.eyebrow {{ color: var(--c-hit); font-size: 12px; font-weight: 800; letter-spacing: .1em; margin-bottom: -48px; }}
.statgrid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin-top: 16px; }}
.stat {{ display: grid; grid-template-columns: auto 1fr; column-gap: 10px; align-items: baseline;
         background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 14px 16px; }}
.stat b {{ grid-row: 1 / span 2; font-size: 28px; line-height: 1; color: var(--c-hit); font-variant-numeric: tabular-nums; }}
.stat span {{ font-weight: 750; font-size: 13.5px; line-height: 1.2; }}
.stat small {{ color: var(--muted); font-size: 11.5px; line-height: 1.3; }}
.stat.paidstat b {{ color: var(--c-paid); }} .stat.growthstat b {{ color: var(--c-good); font-size: 24px; }}
.verdict {{ margin-top: 12px; padding: 20px 22px; border-radius: 16px; color: #fff;
            background: linear-gradient(125deg, #10243e, #1f5799); box-shadow: 0 12px 30px rgba(20,66,116,.16); }}
.verdict .label {{ display: inline-block; color: #bcd9ff; font-size: 12px; font-weight: 800; letter-spacing: .08em; margin-bottom: 5px; }}
.verdict h3 {{ font-size: 20px; line-height: 1.4; }}
.verdict p {{ color: #dceaff; margin-top: 5px; font-size: 14px; max-width: 78ch; }}
.sowhat {{ list-style: none; padding: 0; margin-top: 12px; display: grid; gap: 7px; }}
.sowhat li {{ display: flex; gap: 10px; align-items: baseline; color: #dceaff; font-size: 14.5px; line-height: 1.5; }}
.sowhat b {{ flex: 0 0 auto; font-size: 12px; color: #10243e; background: #bcd9ff; border-radius: 999px; padding: 1px 9px; }}
.action p.do {{ color: var(--ink); font-size: 14.5px; line-height: 1.55; }}
.action details.why {{ margin-top: 8px; font-size: 13px; color: var(--muted); }}
.action details.why summary {{ cursor: pointer; font-weight: 650; }}
.action details.why p {{ margin-top: 6px; color: var(--ink2); font-size: 13px; }}
.gapst {{ font-size: 12px; font-weight: 800; border-radius: 999px; padding: 2px 9px; white-space: nowrap; }}
.gapst.open {{ color: var(--c-good); background: color-mix(in srgb, var(--c-good) 12%, transparent); }}
.gapst.closed {{ color: var(--muted); background: color-mix(in srgb, var(--muted) 14%, transparent); }}
.fmtgrid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; }}
.fmt {{ min-width: 0; display: flex; flex-direction: column; background: var(--surface); border: 1px solid var(--border); border-top: 3px solid var(--c-hit); border-radius: 14px; padding: 16px 18px; }}
.fmthead {{ display: flex; align-items: baseline; gap: 8px; }}
.fmttag {{ font-size: 12px; font-weight: 800; color: var(--c-hit); background: var(--hit-bg); border-radius: 999px; padding: 2px 9px; }}
.fmt h3 {{ font-size: 16px; line-height: 1.4; }}
.fmt h4 {{ font-size: 12px; color: var(--muted); letter-spacing: .06em; margin: 12px 0 4px; }}
.fmt ul {{ margin: 0; padding-left: 1.1em; display: grid; gap: 5px; font-size: 13.5px; }}
.fmt ul.seen {{ color: var(--ink2); }}
.fmt ul.moves li {{ font-weight: 600; }}
@media (max-width: 900px) {{ .fmtgrid {{ grid-template-columns: 1fr; }} }}
/* review */
.rvlist {{ display: grid; gap: 10px; }}
.rv {{ display: flex; gap: 14px; background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 14px 16px; }}
.rvst {{ flex: 0 0 auto; align-self: flex-start; font-size: 12px; font-weight: 800; border-radius: 999px; padding: 3px 10px; }}
.rvst.ok {{ color: var(--c-good); background: color-mix(in srgb, var(--c-good) 12%, transparent); }}
.rvst.bad {{ color: var(--c-paid); background: var(--paid-bg); }}
.rvst.part {{ color: var(--c-near); background: var(--near-bg); }}
.rvst.wait {{ color: var(--muted); background: color-mix(in srgb, var(--muted) 14%, transparent); }}
.rv h4 {{ font-size: 15px; margin-bottom: 3px; }} .rv p {{ color: var(--ink2); font-size: 13.5px; }}
/* shows */
.showgrid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 12px; }}
.show {{ background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 16px 18px; }}
.showhead {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }}
.showhead h4 {{ font-size: 16px; }}
.showst {{ margin-left: auto; font-size: 12px; font-weight: 800; color: var(--c-hit); }}
.eps {{ display: flex; flex-wrap: wrap; gap: 6px; margin: 10px 0 8px; }}
.ep {{ display: flex; flex-direction: column; min-width: 64px; background: var(--hit-bg); border-radius: 8px; padding: 5px 9px; font-size: 13px; font-variant-numeric: tabular-nums; }}
.ep b {{ font-size: 11px; color: var(--c-hit); }}
.show p {{ color: var(--ink2); font-size: 13.5px; }}
/* 2026-12 汇报→决策→落地 */
.copybtn {{ margin-left: 12px; vertical-align: middle; font: inherit; font-size: 12.5px; font-weight: 700; color: var(--c-hit); background: var(--hit-bg); border: 1px solid color-mix(in srgb, var(--c-hit) 35%, transparent); border-radius: 999px; padding: 4px 12px; cursor: pointer; }}
.copybtn.done {{ color: var(--c-good); }}
.decgrid {{ display: grid; gap: 12px; }}
.dec {{ display: flex; gap: 14px; background: var(--surface); border: 1px solid var(--border); border-left: 4px solid var(--c-near); border-radius: 14px; padding: 16px 18px; }}
.decno {{ flex: none; width: 30px; height: 30px; border-radius: 50%; background: var(--c-near); color: #fff; font-weight: 800; display: grid; place-items: center; }}
.decbody {{ min-width: 0; flex: 1; }}
.dec h3 {{ font-size: 17px; line-height: 1.4; }}
.dec .rec {{ margin-top: 6px; font-size: 15px; font-weight: 600; }}
.rectag {{ font-size: 12px; font-weight: 800; color: #fff; background: var(--c-good); border-radius: 6px; padding: 1px 7px; margin-right: 8px; }}
.decwhy {{ margin: 8px 0 0; padding-left: 1.1em; color: var(--ink2); font-size: 13.5px; display: grid; gap: 4px; }}
.decmeta {{ display: grid; grid-template-columns: 1fr 1fr; gap: 8px 18px; margin: 10px 0 0; font-size: 13px; }}
.decmeta dt {{ color: var(--muted); font-size: 12px; font-weight: 700; }}
.decmeta dd {{ margin: 0; }}
.dec .proof {{ padding-top: 10px; }}
.tdlist {{ display: grid; gap: 12px; }}
.td {{ display: grid; grid-template-columns: 200px 1fr; gap: 16px; background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 14px; }}
.tdthumb img {{ width: 100%; aspect-ratio: 16/9; object-fit: cover; border-radius: 9px; display: block; background: var(--grid); }}
.tdbody {{ min-width: 0; }}
.td h3 {{ font-size: 15.5px; line-height: 1.45; }}
.td h3 a {{ color: var(--ink); text-decoration: none; }}
.tdstats {{ color: var(--muted); font-size: 12.5px; margin-top: 3px; }}
.tdwhy {{ margin-top: 8px; font-size: 14px; }}
.tdwhy b {{ color: var(--c-hit); margin-right: 8px; font-size: 12.5px; }}
.tdparts {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; margin: 10px 0 0; }}
.tdparts div {{ background: color-mix(in srgb, var(--grid) 45%, transparent); border-radius: 9px; padding: 7px 9px; }}
.tdparts dt {{ font-size: 11.5px; font-weight: 800; color: var(--muted); }}
.tdparts dd {{ margin: 2px 0 0; font-size: 13px; line-height: 1.45; }}
.tduse {{ margin-top: 10px; font-size: 14px; font-weight: 600; }}
.tduse .fmttag {{ margin-right: 8px; }}
table.pb td {{ vertical-align: top; font-size: 13.5px; }}
.pbrule {{ color: var(--ink2); font-size: 13px; margin-top: 2px; }}
.pbst {{ font-size: 12px; font-weight: 800; border-radius: 999px; padding: 2px 9px; white-space: nowrap; }}
.pbst.ok {{ color: var(--c-good); background: color-mix(in srgb, var(--c-good) 12%, transparent); }}
.pbst.watch {{ color: var(--c-near); background: color-mix(in srgb, var(--c-near) 14%, transparent); }}
.pbst.dead {{ color: var(--muted); background: color-mix(in srgb, var(--muted) 14%, transparent); }}
tr.dead td {{ color: var(--muted); }}
.pbn {{ color: var(--muted); font-size: 12px; margin-top: 3px; white-space: nowrap; }}
.pbnew {{ margin-left: 6px; font-size: 11px; font-weight: 800; color: var(--c-hit); background: var(--hit-bg); border-radius: 5px; padding: 1px 5px; }}
table.pb details summary {{ cursor: pointer; color: var(--c-hit); font-size: 12.5px; white-space: nowrap; }}
table.pb details ul {{ margin: 6px 0 0; padding-left: 1.1em; font-size: 12.5px; color: var(--ink2); display: grid; gap: 3px; min-width: 220px; }}
@media (max-width: 720px) {{
  .td {{ grid-template-columns: 1fr; }} .tdthumb {{ max-width: 180px; }}
  .tdparts {{ grid-template-columns: 1fr 1fr; }} .decmeta {{ grid-template-columns: 1fr; }}
  .copybtn {{ display: block; margin: 8px 0 0; }}
}}
@media print {{ .copybtn {{ display: none; }} }}
/* interview radar */
.ivh {{ font-size: 15px; margin: 22px 0 8px; display: flex; flex-wrap: wrap; align-items: baseline; gap: 8px; }}
.ivh .cnt {{ font-size: 12.5px; font-weight: 500; color: var(--muted); }}
table.ivt {{ min-width: 720px; }}
table.ivt td .chip {{ white-space: nowrap; }}
/* english radar */
.ergrid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 12px; margin-bottom: 16px; }}
.er {{ background: var(--surface); border: 1px solid var(--border); border-top: 3px solid var(--c-mid); border-radius: 14px; padding: 16px 18px; }}
.erhead {{ display: flex; gap: 8px; align-items: baseline; justify-content: space-between; }}
.erhead h4 {{ font-size: 15.5px; }}
.erst {{ flex: 0 0 auto; font-size: 12px; font-weight: 800; color: var(--c-mid); background: var(--mid-bg); border-radius: 999px; padding: 2px 9px; }}
.erev {{ color: var(--ink2); font-size: 13.5px; margin-top: 6px; }}
.erang {{ font-size: 13.5px; margin-top: 8px; padding-top: 8px; border-top: 1px dashed var(--border); }}
.erang b {{ color: var(--c-mid); margin-right: 8px; font-size: 12px; }}
/* action board */
.actiongrid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin-top: 16px; }}
.action {{ display: flex; flex-direction: column; background: var(--surface); border: 1px solid var(--border);
           border-top: 3px solid var(--c-hit); border-radius: 14px; padding: 16px 18px; }}
.actionmeta {{ display: flex; align-items: center; gap: 8px; color: var(--muted); font-size: 12px; }}
.priority {{ color: var(--c-hit); background: var(--hit-bg); font-weight: 800; border-radius: 999px; padding: 2px 8px; }}
.action h3 {{ font-size: 16px; line-height: 1.4; margin: 12px 0 6px; }}
.action p {{ color: var(--ink2); font-size: 13.5px; }}
.proof {{ display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-top: auto; padding-top: 14px; font-size: 11.5px; }}
.proof b {{ color: var(--muted); margin-right: 2px; }}
.proof a {{ color: var(--c-hit); text-decoration: none; background: var(--hit-bg); border-radius: 5px; padding: 2px 6px; }}
/* tldr */
.tgrid {{ display: grid; gap: 12px; margin-top: 16px; }}
.tcard {{ display: flex; gap: 14px; background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 16px 18px; }}
.tnum {{ flex: 0 0 30px; height: 30px; border-radius: 8px; background: var(--hit-bg); color: var(--c-hit); font-weight: 800; display: grid; place-items: center; }}
.tcard h4 {{ font-size: 15.5px; margin-bottom: 3px; }}
.tcard p {{ color: var(--ink2); font-size: 14px; }}
/* cards */
.cards {{ display: grid; gap: 14px; }}
.card {{ display: flex; gap: 16px; background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 14px; }}
.card.hero {{ flex-direction: column; gap: 10px; }}
.card.hero .thumbwrap {{ width: 100%; max-height: 380px; }}
.thumbwrap {{ position: relative; flex: 0 0 210px; width: 210px; border-radius: 10px; overflow: hidden; align-self: flex-start; }}
.card.hero .thumbwrap {{ width: 100%; flex: none; }}
.thumbwrap img {{ width: 100%; display: block; aspect-ratio: 16/9; object-fit: cover; }}
.rank {{ position: absolute; top: 8px; left: 8px; background: rgba(0,0,0,.72); color: #fff; font-weight: 800; border-radius: 8px; padding: 2px 10px; font-size: 14px; }}
.cbody {{ flex: 1; min-width: 0; }}
.chiprow {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }}
.chip {{ font-size: 12px; font-weight: 700; border-radius: 999px; padding: 2px 10px; }}
.chip.sm {{ flex: 0 0 auto; align-self: flex-start; margin-top: 2px; }}
.chip.hit {{ background: var(--hit-bg); color: var(--c-hit); }}
.chip.near {{ background: var(--near-bg); color: var(--c-near); }}
.chip.paid {{ background: var(--paid-bg); color: var(--c-paid); }}
.chip.miss {{ background: var(--bg); color: var(--muted); border: 1px solid var(--border); }}
.chip.mid {{ background: var(--mid-bg); color: var(--c-mid); }}
/* keyword tables */
td.kw {{ font-weight: 700; white-space: nowrap; }}
.kwsrc {{ display: block; color: var(--muted); font-size: 12px; margin-top: 1px; }}
.hookgrid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 12px; }}
.hookcard {{ background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 16px 18px; }}
.hookcard h4 {{ font-size: 15px; margin-bottom: 10px; }}
.hooklist {{ display: flex; flex-direction: column; gap: 7px; }}
.hk {{ display: flex; align-items: baseline; gap: 8px; font-size: 13.5px; }}
.hk b {{ color: var(--ink); min-width: 74px; }}
.hk i {{ font-style: normal; color: var(--muted); font-size: 12.5px; }}
.hk em {{ font-style: normal; margin-left: auto; color: var(--c-hit); font-size: 12.5px; font-variant-numeric: tabular-nums; }}
.chip.ghost {{ background: transparent; border: 1px solid var(--border); color: var(--ink2); font-weight: 500; }}
.chip.gap {{ background: var(--near-bg); color: var(--c-near); font-weight: 600; }}
.chip.lang {{ background: transparent; border: 1px dashed var(--border); color: var(--muted); font-weight: 500; }}
.chip.emo {{ background: var(--hit-bg); color: var(--c-hit); font-weight: 600; }}
.card h3 {{ font-size: 16.5px; line-height: 1.45; margin-bottom: 8px; }}
.card.hero h3 {{ font-size: 20px; }}
.card h3 a, .row a {{ text-decoration: none; }}
.card h3 a:hover, .row a:hover {{ text-decoration: underline; }}
.metrics {{ display: flex; flex-wrap: wrap; gap: 14px; color: var(--ink2); font-size: 13.5px; }}
.metrics b {{ color: var(--ink); font-size: 15px; }}
.m.lpk b {{ color: var(--c-hit); }}
.m.grow {{ color: var(--c-good); }} .m.grow b {{ color: var(--c-good); }}
.m.stale {{ color: var(--muted); font-size: 12.5px; }}
.m.flat {{ color: var(--c-paid); }} .m.flat b {{ color: var(--c-paid); }}
.tags {{ margin-top: 8px; display: flex; flex-wrap: wrap; gap: 6px; }}
.tag {{ font-size: 12px; color: var(--c-hit); background: var(--hit-bg); border-radius: 6px; padding: 1px 8px; }}
.note {{ margin-top: 9px; color: var(--ink2); font-size: 13.5px; border-left: 3px solid var(--grid); padding-left: 10px; }}
.note.sm {{ margin-top: 5px; }}
/* compact rows */
.rows {{ display: grid; gap: 10px; }}
.row {{ display: flex; gap: 12px; background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 12px 14px; }}
.rmain {{ min-width: 0; }}
.rmain > a {{ font-weight: 600; text-decoration: none; font-size: 14.5px; line-height: 1.45; display: block; }}
.rmeta {{ color: var(--muted); font-size: 12.5px; }}
.rdelta {{ margin-top: 4px; font-size: 12.5px; }}
/* chart */
.chartbox {{ background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 18px 14px 8px; }}
.legend {{ display: flex; flex-wrap: wrap; gap: 18px; padding: 4px 10px 10px; font-size: 13px; color: var(--ink2); }}
.legend i {{ display: inline-block; width: 11px; height: 11px; border-radius: 50%; margin-right: 6px; }}
svg {{ width: 100%; height: auto; display: block; }}
.grid {{ stroke: var(--grid); stroke-width: 1; }}
.axis {{ stroke: var(--axisc); stroke-width: 1.5; }}
.tick {{ fill: var(--muted); font-size: 12px; }}
.dlabel {{ fill: var(--ink2); font-size: 12px; font-weight: 600; }}
.dot {{ stroke: var(--surface); stroke-width: 2; }}
.ref {{ stroke: var(--axisc); stroke-dasharray: 5 4; stroke-width: 1.4; }}
.ref.danger {{ stroke: var(--c-paid); opacity: .75; }}
.ref.breakout {{ stroke: var(--c-hit); opacity: .8; stroke-dasharray: 2 4; }}
.reflabel {{ fill: var(--muted); font-size: 12px; font-weight: 600; }}
.reflabel.danger {{ fill: var(--c-paid); }}
.reflabel.breakout {{ fill: var(--c-hit); }}
/* themes & patterns */
.themes {{ display: grid; gap: 12px; }}
.theme {{ background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 16px 18px; }}
.thead {{ display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-bottom: 6px; }}
.theme h4 {{ font-size: 16px; }}
.theme p {{ color: var(--ink2); font-size: 14px; }}
.pgrid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 12px; }}
.pat {{ background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 16px 18px; }}
.pat h4 {{ margin-bottom: 4px; font-size: 15.5px; }}
.pat p {{ color: var(--ink2); font-size: 13.5px; }}
.ex {{ margin-top: 8px; display: flex; flex-wrap: wrap; gap: 6px; }}
.ex span {{ font-size: 12.5px; color: var(--c-hit); background: var(--hit-bg); border-radius: 6px; padding: 2px 8px; }}
/* table */
.tblwrap {{ overflow-x: auto; background: var(--surface); border: 1px solid var(--border); border-radius: 14px; }}
table {{ border-collapse: collapse; width: 100%; min-width: 880px; font-size: 13.5px; }}
th, td {{ text-align: left; padding: 9px 12px; border-top: 1px solid var(--grid); vertical-align: top; }}
thead th {{ border-top: none; color: var(--muted); font-size: 12.5px; white-space: nowrap; position: sticky; top: 0; background: var(--surface); }}
td.num, th.num {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }}
.paidnum {{ color: var(--c-paid); font-weight: 700; }}
td.dim {{ color: var(--muted); white-space: nowrap; }}
td a {{ text-decoration: none; font-weight: 600; }}
.notecell {{ color: var(--ink2); font-size: 12.8px; min-width: 300px; }}
.excl {{ color: var(--c-paid); font-size: 13.5px; margin-top: 10px; }}
.warn {{ color: var(--c-near); }}
/* footer */
.method {{ background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 20px 22px; margin-top: 16px; }}
.method h4 {{ margin: 12px 0 4px; }} .method h4:first-child {{ margin-top: 0; }}
.method p, .method li {{ color: var(--ink2); font-size: 14px; }}
.method code {{ background: var(--bg); border: 1px solid var(--border); border-radius: 6px; padding: 1px 7px; font-size: 12.5px; }}
footer {{ margin-top: 40px; color: var(--muted); font-size: 12.5px; }}
@media (max-width: 720px) {{
  .wrap {{ padding: 16px 14px 64px; }}
  header.top {{ padding-top: 22px; }}
  .jumpbar {{ margin-left: -14px; margin-right: -14px; padding-left: 14px; padding-right: 14px; }}
  .statgrid {{ grid-template-columns: repeat(2, 1fr); }}
  .stat {{ padding: 12px; }} .stat b {{ font-size: 24px; }}
  .stat.growthstat b {{ font-size: 20px; }}
  .actiongrid {{ grid-template-columns: 1fr; }}
  .action {{ min-height: 0; }}
  .card {{ flex-direction: column; }}
  .thumbwrap {{ width: 100%; flex: none; }}
  h1 {{ font-size: 26px; }}
  h2 {{ font-size: 20px; scroll-margin-top: 54px; }}
  h2 .cnt {{ display: block; margin-left: 0; margin-top: 2px; font-size: 13px; }}
  .eyebrow {{ margin-bottom: -46px; }}
  .tcard {{ padding: 14px; gap: 10px; }}
  .tnum {{ flex-basis: 26px; width: 26px; height: 26px; }}
  .verdict {{ padding: 17px; }} .verdict h3 {{ font-size: 17px; }}
  .chartbox {{ overflow-x: auto; }}
  .chartbox svg {{ min-width: 680px; }}
}}
@media print {{
  :root {{ color-scheme: light; --bg:#fff; --surface:#fff; --ink:#000; --ink2:#333; --muted:#666; }}
  .wrap {{ max-width: none; padding: 0; }} .weeks, .jumpbar {{ display: none; }}
  header.top {{ padding-top: 0; }} section, article, .tcard, .stat, .theme, .pat {{ break-inside: avoid; }}
  .verdict {{ background: #eef5ff; color: #10243e; box-shadow: none; }}
  .verdict .label, .verdict p {{ color: #254e7f; }} a {{ text-decoration: none; }}
}}
</style>
</head>
<body>
<div class="wrap">

<header class="top">
  <div class="kicker">粤语财经 YOUTUBE 情报站<a class="ownlink" href="https://claude.ai/artifact/6tRcCLTcfiPC7T4rDnLLcL" target="_blank" rel="noopener">自家频道体检(内部)→</a></div>
  <h1>爆款周报 · {esc(cur.get("label", WEEK))}</h1>
  <p class="sub">统计窗口 {esc(cur.get("range", ""))}(上周 {esc(cur.get("prev_range", ""))} 做对照)。榜单以粤语频道为主,普通话账号打标对照,英文 Podcast 顶流单列为选题预警雷达。</p>
  <div class="badges">
    <span class="badge">爆款标准:播放 ≥ <b>3w</b> · 评论 ≥ <b>20</b> · 点赞 ≥ <b>1k</b></span>
    <span class="badge">基础投流红线:赞/千播 &lt; <b>8</b></span>
    <span class="badge">监测频道 <b>{len(data["channels"])}</b> 个 · 入库视频 <b>{len(data["videos"])}</b> 条</span>
    <span class="badge">数据采集 <b>{gen_date}</b></span>
  </div>
  __NAV__
</header>

<div class="jumpbar"><nav class="jumpnav" aria-label="页面快捷导航">
  <a href="#brief">30 秒复盘</a>{'<a href="#decide">要拍板</a>' if decisions else ''}{'<a href="#teardown">爆款拆解</a>' if teardowns else ''}{'<a href="#formats">三类节目</a>' if formats else ''}{'<a href="#playbook">打法库</a>' if playbook_section else ''}{action_jump}{'<a href="#gaps">题材空位</a>' if gaps else ''}{'<a href="#review">上期复盘</a>' if review else ''}<a href="#hits">爆款证据</a>{'<a href="#shows">新节目</a>' if shows else ''}<a href="#topics">选题与标题</a><a href="#radar">投流识别</a>{'<a href="#interviews">访谈雷达</a>' if iv_section else ''}<a href="#en">英文雷达</a><a href="#channels">频道体检</a><a href="#method">口径说明</a>
</nav></div>

<section id="brief" class="brief">
  <div class="eyebrow">EXECUTIVE BRIEF</div>
  <h2>30 秒复盘{meeting_btn}</h2>
  <div class="statgrid">{stats_html}</div>
  <div class="verdict">
    <span class="label">本周判断</span>
    {verdict_inner}
  </div>
</section>

{decisions_section}
{teardowns_section}
{formats_section}
{playbook_section}
{actions_section}
{gaps_section}
{review_section}

<section id="signals">
  <h2>关键变化<span class="cnt">支撑本周判断的 {len(cur.get("tldr", []))} 条信号</span></h2>
  <div class="tgrid">{tldr_html}</div>
</section>
{shows_section}

<section id="hits">
  <h2>本周爆款榜<span class="cnt">{esc(cur.get("range", ""))} · 三项全达标 {len(hits_this)} 条</span></h2>
  <p class="secdesc">同时满足播放 ≥3w、评论 ≥20、点赞 ≥1k 的中文内容,按播放量排序。</p>
  <div class="cards">{hero_html}</div>
</section>

<section id="topics">
  <h2>中腰部选题池<span class="cnt">{esc(cur.get("range", ""))} · {len(mid_this)} 条</span></h2>
  <p class="secdesc">播放 ≥1.5w、点赞 ≥500、评论 ≥10 —— 达不到爆款量级,但数据真实、题材成立。这一层看的不是「怎么打爆」,而是<b>「大家在做什么题」</b>:可复用的选题、可借的角度、可测试的方向都在这里。{legacy_note}</p>
  <div class="rows">{mid_html}</div>
</section>

<section>
  <h2>选题关键词<span class="cnt">双周中文内容 {len(KW_POOL)} 条 · 已剔除投流</span></h2>
  <p class="secdesc">对两周所有真实中文内容的标题做分词统计,按<b>累计播放</b>排序——出现得多不等于带量,这张表看的是「哪个词真的带来播放」。均播是该词下的平均水平,可以据此判断一个题值不值得做。</p>
  <div class="tblwrap"><table>
    <thead><tr><th>关键词</th><th class="num">出现</th><th class="num">累计播放</th><th class="num">均播</th><th>该词下最高播放的一条</th></tr></thead>
    <tbody>{kw_rows(TOPICS)}</tbody>
  </table></div>
</section>

<section>
  <h2>标题钩子词<span class="cnt">按最高播放排序</span></h2>
  <p class="secdesc">四类情绪钩子在本双周内容里的实际使用情况。写标题时按类取词,不要同类堆叠——一个恐慌词 + 一个悬念词的组合,比三个恐慌词更有效。</p>
  <div class="hookgrid">{hook_html}</div>
</section>

<section>
  <h2>差一口气<span class="cnt">{len(near_this)} 条</span></h2>
  <p class="secdesc">播放接近或已过 3w、互动真实,但有一项未达标——标出的差距就是下一步的优化目标。</p>
  <div class="cards">{near_html}</div>
</section>

<section id="radar">
  <h2>播放 × 互动:一张图识别投流</h2>
  <p class="secdesc">每个点是一条近两周播放 ≥2w 的中文视频。横轴播放量(对数),纵轴赞/千播。右下角=高播放低赞率,是否买量还要看评论密度(页面「疑似投流」要求赞率与评论密度同时偏低);5w 观察线用于提醒:内容进入泛人群推荐池后,互动浓度下滑不一定代表内容变差。悬停查看明细。</p>
  <div class="chartbox">
    <div class="legend">
      <span><i style="background:var(--c-hit)"></i>爆款</span>
      <span><i style="background:var(--c-near)"></i>差一口气</span>
      <span><i style="background:var(--c-paid)"></i>疑似投流</span>
      <span><i style="background:var(--c-miss)"></i>未达标</span>
    </div>
    {scatter_svg()}
  </div>
</section>

<section>
  <h2>投流观察席<span class="cnt">{len(paid_all)} 条</span></h2>
  <p class="secdesc">高播放但赞率与评论密度同时断崖(赞/千播低于分档红线且评论/千播 &lt;0.2),或 3w 以上评论 ≤5 且赞率低于 8;点赞绝对数满 1,000 的一律不标注——这个盘里被标过的内容点赞都在 53 到 334 之间,上千个赞是另一回事。这是由公开数据形态推出的信号,无法外部核实;这些内容的数字不作选题参考。</p>
  <div class="rows">{paid_html}</div>
</section>

<section>
  <h2>选题地图<span class="cnt">双周题材聚类</span></h2>
  <div class="themes">{themes_html}</div>
</section>

<section>
  <h2>爆款六式<span class="cnt">从双周爆款反推的标题打法</span></h2>
  <div class="pgrid">{patterns_html}</div>
</section>

<section>
  <h2>上周对照榜<span class="cnt">{esc(cur.get("prev_range", ""))} · 爆款 {len(hits_prev)} 条</span></h2>
  <div class="cards">{prev_html}</div>
  <div class="rows" style="margin-top:12px">{prev_rest_html}</div>
</section>

{iv_section}

<section id="en">
  <h2>英文区选题雷达<span class="cnt">{len(EN_CHANNELS)} 档英文 Podcast</span></h2>
  <p class="secdesc">英文顶流的题材通常领先中文区 3–7 天,节目形态领先更久。上面是本周值得借的趋势和粤语区的接法,下面是原始清单。监测:{esc(" / ".join(EN_CHANNELS))}。</p>
  {f'<div class="ergrid">{en_radar_html}</div>' if en_radar_html else ''}
  <div class="rows">{en_html}</div>
</section>

<section id="channels">
  <h2>频道体检表<span class="cnt">{len(data["channels"])} 个监测位</span></h2>
  <div class="tblwrap"><table>
    <thead><tr><th>类型</th><th>频道</th><th class="num">订阅</th><th class="num">本周自然爆款</th><th class="num">上周自然爆款</th><th class="num">本周疑似投流</th><th class="num">双周自然最高</th><th>运营观察</th></tr></thead>
    <tbody>{''.join(rows)}</tbody>
  </table></div>
  {excluded_html}
</section>

<section id="method">
  <h2>口径说明</h2>
  <div class="method">
    <h4>爆款判定</h4>
    <p>播放 ≥ 30,000 且 评论 ≥ 20 且 点赞 ≥ 1,000,三项同时满足。{paid_example}辅助指标「赞/千播」采用分档红线:常规量级 &lt;8、10w 以上 &lt;7、50w 以上 &lt;4 且评论/千播 &lt;0.2 才判疑似投流;评论 ≤5 且赞率低于 8 也会标注；娱乐向的懒人包和访谈赞率天然偏低，评论密度正常就不标。单看赞率会把懒人包、长访谈这类天然低赞率但评论正常的内容误判成买量;所有「疑似投流」都是公开数据推断,无法外部核实。这样可避免把百万级自然破圈后的互动稀释误判成买量。</p>
    {'<h4>访谈栏目雷达</h4><p>按栏目片单抓同行访谈,不受频道名单和「当周发布」限制。片单上的播放数是取整后的(例如 17.8 万),新集再补抓准确的点赞和评论。慢热=上线满 14 天、一周还涨 ≥1 万或 ≥15%(且 ≥3,000),要两周的数相减,所以雷达第一期没有慢热榜。同嘉宾对照只认一年内、至少上过两档栏目的嘉宾。播放不到 1 万的集不判是否投流。</p>' if iv_section else ''}
    <h4>采集口径</h4>
    <p>每频道取最新 40 条常规视频(不含 Shorts),先以播放 ≥1.2w 预筛,再抓取完整互动数据。周五至周日发布的视频可能尚未发酵完,下一期复查补录。采集与维护步骤保留在项目说明中,不占用周报阅读路径。</p>
  </div>
</section>

<footer>粤语财经爆款周报 · {WEEK} · 数据来自 YouTube 公开页面,采集于 {gen_date} · 供内容策划参考</footer>
</div>
{COPY_JS}
<script src="__ASSETS__zh.js" defer></script>
</body>
</html>"""

(ROOT / "weeks").mkdir(exist_ok=True)
(ROOT / "weeks" / f"{WEEK}.html").write_text(page.replace("__NAV__", nav("")).replace("__ASSETS__", "../assets/"))
outs = [f"weeks/{WEEK}.html"]
if WEEK == all_weeks[0]:                      # newest week is also the landing page
    (ROOT / "index.html").write_text(page.replace("__NAV__", nav("weeks/")).replace("__ASSETS__", "assets/"))
    outs.append("index.html")
print(f"built {' + '.join(outs)}  ({len(page)//1024} KB) · 本周爆款 {len(hits_this)} · "
      f"差一口气 {len(near_this)} · 投流 {len(paid_all)} · 上周爆款 {len(hits_prev)}")
