#!/usr/bin/env python3
"""Collect competitor videos through the YouTube Data API v3 — the cloud replacement for collect.py.

Same output as collect.py (data/<上一ISO周>.json, same fields), so build.py needs no change.
The API key comes from the cloud environment's network secret (header X-Goog-Api-Key on
www.googleapis.com); on a Mac set YOUTUBE_API_KEY instead. Cost: ~3 quota units per channel,
about 100 of the 10,000 daily free units per run. No bot checks, so no backfill.py step.

How it mirrors collect.py's yt-dlp view of each channel's 「影片」tab:
  - uploads playlist minus live-stream replays and Shorts (the API has no tab, see is_stream/is_short)
  - latest 40 of those, views >= CAND_VIEWS, first MAX_CAND (MAX_CAND_EN for English)
  - uploads older than CUTOFF dropped

Run:  python3 collect_api.py [--out data/2026-W49.json]
"""
import argparse, datetime, json, os, pathlib, re, sys, urllib.error, urllib.parse, urllib.request

from channels import CHANNELS

ROOT = pathlib.Path(__file__).parent
API = "https://www.googleapis.com/youtube/v3/"
KEY = os.environ.get("YOUTUBE_API_KEY")
TODAY = datetime.date.today()
_monday = TODAY - datetime.timedelta(days=TODAY.weekday())
CUTOFF = (_monday - datetime.timedelta(days=14)).strftime("%Y%m%d")
ISO = (TODAY - datetime.timedelta(days=7)).isocalendar()
WEEK = f"{ISO[0]}-W{ISO[1]:02d}"
LISTED = 80            # collect.py saw only the latest 40; daily-posting channels need more to cover two weeks
CAND_VIEWS = 12000
MAX_CAND = 40          # no need to ration fetches through the API (collect.py capped at 16)
MAX_CAND_EN = 40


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
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def is_short(dur):
    # Shorts can run up to 3 minutes; a long-form upload that short and above the view floor is rare
    return dur is not None and dur <= 180


def is_stream(v):
    # Live replays carry liveStreamingDetails; so do Premieres, which DO sit on the 「影片」tab.
    # Checked against yt-dlp's tab on W49 (2026-12): a premiere is published the moment it starts
    # (publishedAt within seconds of actualStartTime); a live replay is published only after the
    # broadcast ends, typically about an hour later.
    live = v.get("liveStreamingDetails")
    if not live or not live.get("actualStartTime"):
        return False
    start = datetime.datetime.fromisoformat(live["actualStartTime"].replace("Z", "+00:00"))
    pub = datetime.datetime.fromisoformat(v["snippet"]["publishedAt"].replace("Z", "+00:00"))
    return abs((pub - start).total_seconds()) > 300


def day_of(v):
    live = v.get("liveStreamingDetails", {})
    iso = live.get("actualStartTime") or v["snippet"]["publishedAt"]
    return datetime.datetime.fromisoformat(iso.replace("Z", "+00:00")).strftime("%Y%m%d")


def channel(cat, name, handle, lang):
    try:
        items = call("channels", part="contentDetails,statistics,snippet", forHandle="@" + handle).get("items")
        if not items:
            return {"channel": name, "error": f"ERROR: handle @{handle} not found"}, []
        ch = items[0]
        up = ch["contentDetails"]["relatedPlaylists"]["uploads"]
        # channels that stream daily need more than one page of uploads to fill 40 tab videos
        vids, token = [], None
        for _ in range(4):
            p = dict(part="contentDetails", playlistId=up, maxResults=50)
            if token:
                p["pageToken"] = token
            page = call("playlistItems", **p)
            ids = [i["contentDetails"]["videoId"] for i in page["items"]]
            if ids:
                vids += call("videos", part="snippet,statistics,contentDetails,liveStreamingDetails",
                             id=",".join(ids))["items"]
            token = page.get("nextPageToken")
            on_tab = [v for v in vids if not is_stream(v) and not is_short(seconds(v["contentDetails"].get("duration")))]
            oldest = min((v["snippet"]["publishedAt"][:10].replace("-", "") for v in vids), default="99999999")
            if not token or len(on_tab) >= LISTED or oldest < CUTOFF:
                break
    except urllib.error.HTTPError as e:
        return {"channel": name, "error": f"ERROR: HTTP {e.code} {e.reason}"}, []
    vids.sort(key=lambda v: v["snippet"]["publishedAt"], reverse=True)
    tab = [v for v in vids if v["snippet"].get("liveBroadcastContent") == "none"
           and not is_stream(v) and not is_short(seconds(v["contentDetails"].get("duration")))][:LISTED]
    cap = MAX_CAND_EN if lang == "英语" else MAX_CAND
    cands = [v for v in tab if int(v.get("statistics", {}).get("viewCount", 0)) >= CAND_VIEWS][:cap]
    subs = int(ch["statistics"]["subscriberCount"]) if not ch["statistics"].get("hiddenSubscriberCount") else None
    info = {"cat": cat, "channel": name, "handle": handle, "lang": lang, "subs": subs, "n_listed": len(tab)}
    out = []
    for v in cands:
        sn, st = v["snippet"], v.get("statistics", {})
        d = day_of(v)
        if d < CUTOFF:
            continue
        th = sn.get("thumbnails", {})
        out.append({"id": v["id"], "title": sn["title"], "upload_date": d,
                    "view_count": int(st["viewCount"]) if "viewCount" in st else None,
                    "like_count": int(st["likeCount"]) if "likeCount" in st else None,
                    "comment_count": int(st["commentCount"]) if "commentCount" in st else None,
                    "duration": seconds(v["contentDetails"].get("duration")),
                    "channel": sn.get("channelTitle"),
                    "thumbnail": (th.get("maxres") or th.get("high") or th.get("default") or {}).get("url"),
                    "description": (sn.get("description") or "")[:400],
                    "cat": cat, "channel_name": name, "handle": handle, "lang": lang, "subs": subs})
    return info, out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "data" / f"{WEEK}.json"))
    a = ap.parse_args()
    chans, videos = [], []
    for c in CHANNELS:
        info, vs = channel(*c)
        chans.append(info)
        videos += vs
        print(f"[chan] {c[1]}: {len(vs)}" + (f"  {info['error']}" if info.get("error") else ""), flush=True)
    good = [c for c in chans if not c.get("error")]
    if len(videos) < 10 or len(good) < len(CHANNELS) // 2:
        print(f"FATAL: {len(videos)} videos from {len(good)} channels -- refusing to write.", file=sys.stderr)
        sys.exit(2)
    pathlib.Path(a.out).write_text(json.dumps(
        {"generated": datetime.datetime.now().isoformat(), "cutoff": CUTOFF, "source": "youtube-data-api",
         "channels": chans, "videos": videos}, ensure_ascii=False, indent=1))
    print(f"saved {len(videos)} videos -> {a.out}")


if __name__ == "__main__":
    main()
