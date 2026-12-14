"""Channel list shared by collect.py (yt-dlp, Mac) and collect_api.py (YouTube Data API, cloud)."""

CHANNELS = [
    # 2026-10-29 移除 15 周 0 条入库的 華盛証券、Homily小金;Chart-reader CUP 连续 404 已移除。
    ("直接竞品", "富途牛牛", "futuhk", "粤语"),
    ("直接竞品", "老虎证券", "tigerbrokershk", "粤语"),
    ("直接竞品", "漲樂全球通 ZL Global", "zlglobal_hk", "粤语"),
    ("直接竞品", "光大证券国际", "everbrightsecuritiesintl", "粤语"),
    ("直接竞品", "致富 CHIEF", "ChiefGroup", "粤语"),
    ("财经APP", "AASTOCKS", "AASTOCKS_AATV", "粤语"),
    ("中文财经顶流", "小Lin说", "xiao_lin_shuo", "普通话"),
    ("财经垂类(主持类)", "财自FM", "fmchoyg", "粤语"),
    ("财经垂类(主持类)", "Finance730", "Finance730hk", "粤语"),
    ("自媒体", "张志云Papa", "ChiefPaPa", "普通话"),
    ("自媒体", "加密大漂亮", "GiantCutie-CH", "普通话"),
    ("自媒体", "RainIsHere", "RainIsHere", "粤语"),
    ("自媒体", "30岁财务自由", "30FinancialFreedomByAge30", "粤语"),
    ("自媒体", "阿豬 Ah Ju", "ahju", "粤语"),
    ("自媒体", "東網Money18", "Money18-oncc", "粤语"),
    ("自媒体", "菠蘿包工作室 BoLoo", "BolooFinance", "粤语"),
    ("自媒体", "RagaFinance財經台", "RagaFinance", "粤语"),
    ("自媒体", "InvesTalk 講投資", "InvesTalk", "粤语"),
    ("自媒体", "etnet經濟通", "etnethk", "粤语"),
    # 2026-12-14 加:HKET 两档访谈 7 月开播,不在名单里,5 个月 32 集 3 万+ 的访谈一集没进周报。
    ("自媒体", "香港經濟日報 HKET", "hketvideo", "粤语"),
    ("自媒体", "熊麗萍Conita", "conita3706", "粤语"),
    # 英文区:选题与节目形态的参考雷达,不参与中文爆款统计。2026-10-29 起移除 BG2 Pod,
    # 按三类扩充。新加的 handle 首周要看 [chan] 日志有没有 ERROR,失效就换或删。
    ("英文·财经市场", "All-In Podcast", "allin", "英语"),
    ("英文·财经市场", "The Compound", "TheCompoundNews", "英语"),
    ("英文·商业人物", "Acquired", "AcquiredFM", "英语"),
    ("英文·商业人物", "The Diary Of A CEO", "TheDiaryOfACEO", "英语"),
    ("英文·商业人物", "My First Million", "MyFirstMillionPod", "英语"),
    ("英文·科技AI", "Dwarkesh Podcast", "DwarkeshPatel", "英语"),
    ("英文·科技AI", "Lex Fridman", "lexfridman", "英语"),
]
