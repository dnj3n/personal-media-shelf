"""国产片抓取器（来源 634.tv）：聚焦高质量探花、顶流网黄、吃瓜大瓜与精品国产传媒。"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote, urljoin

from curl_cffi import requests as c_req
from lxml import html

from .common import (
    contains_any_keyword,
    iso_now,
    make_item_id,
    match_actress_list,
    normalize_text,
    today_str,
)
from .onlyfans_weimi import CG51_BASE, parse_51cg_articles

BASE_634 = "https://634.tv"

CATEGORY_RULES: list[tuple[str, list[str]]] = [
    (
        "大瓜",
        [
            "大瓜", "吃瓜", "泄密", "流出", "黑料", "门事件", "不雅", "曝光",
            "实锤", "张津瑜", "戴璐", "警花", "校花", "空姐", "女主播", "网红流出",
            "监控", "偷情被抓", "真实乱伦", "热瓜", "全网首发", "反差表", "高颜值校花",
        ],
    ),
    (
        "探花",
        [
            "探花", "杏吧", "小宝", "李寻欢", "文轩", "七天", "鸭哥", "鸭总",
            "大汉刘备", "渣男", "约炮", "约了个", "约到", "外围", "兼职",
            "学生妹", "网约", "酒店实拍", "大神约", "千人斩", "老王", "太子",
            "秦先生", "91大神", "夯先生", "呆哥", "炮哥", "约战", "重金约",
            "极品嫩妹", "会所", "足浴", "推油", "技师", "双飞", "良家",
        ],
    ),
    (
        "网黄",
        [
            "网黄", "糖心", "vlog", "玩偶", "hongkongdoll", "柚子猫", "福利姬",
            "反差", "母狗", "御梦子", "nicolove", "小蜜桃", "奶油", "网红",
            "推特", "onlyfans", "博主", "女仆", "cos", "学妹", "jk", "白丝",
            "黑丝", "玉足", "美缝有约", "咕姆", "娜娜", "米娜", "小桃", "兔娘",
            "私拍", "约粉丝", "榜一大哥", "金主", "自慰", "潮吹", "极品身材",
            "纯欲", "清纯", "人妻", "骚货", "淫荡", "巨乳", "蜜桃臀",
        ],
    ),
    (
        "传媒精品",
        [
            "麻豆", "果冻", "天美", "蜜桃影像", "星空", "精东", "91制片", "凹凸",
            "皇家华人", "香蕉视频", "大象传媒", "爱豆传媒", "兔子先生", "乌鸦传媒",
            "md-", "mdx-", "tm-", "pmc-", "xk-", "jd-", "tsex-", "ras-",
        ],
    ),
]


def _classify_cn_item(title: str, hint: str = "") -> str:
    low = title.lower()
    for cat, kws in CATEGORY_RULES:
        for kw in kws:
            if kw.lower() in low:
                return cat
    return hint or "网黄"


def _extract_cn_creator(title: str) -> list[str]:
    """634.tv 标题常见格式如 '糖心Vlog.圣诞节的惊喜-梓怡学妹'，提取连字符后的博主/系列名。"""
    actors: list[str] = []
    m = re.search(r"[-—－]\s*([^\s\-—－]{2,14})$", title.strip())
    if m:
        name = m.group(1).strip()
        if not re.fullmatch(r"\d+", name) and "完整版" not in name and "高清" not in name:
            actors.append(name)
    m2 = re.match(r"^(糖心Vlog|杏吧|麻豆|天美|果冻|蜜桃|凹凸传媒|渣男探花|小宝探花|李寻欢|文轩探花)", title, re.I)
    if m2 and m2.group(1) not in actors:
        actors.append(m2.group(1))
    return actors[:2]


def _parse_634_page(html_text: str, category_hint: str = "") -> list[dict[str, Any]]:
    doc = html.fromstring(html_text)
    boxes = doc.xpath("//div[contains(@class,'stui-vodlist__box')]")
    out: list[dict[str, Any]] = []
    for idx, box in enumerate(boxes):
        thumb_a = box.xpath(".//a[contains(@class,'stui-vodlist__thumb')][1]")
        if not thumb_a:
            continue
        href = (thumb_a[0].get("href") or "").strip()
        if "/vod/play/" not in href and "/vod/detail/" not in href:
            continue
        url = urljoin(BASE_634, href)
        title = (thumb_a[0].get("title") or "").strip()
        if not title:
            title = box.xpath("string(.//h4//a)").strip()
        if not title:
            continue

        cover = (thumb_a[0].get("data-original") or thumb_a[0].get("data-src") or "").strip()
        if cover.startswith("//"):
            cover = "https:" + cover
        elif cover and not cover.startswith("http"):
            cover = urljoin(BASE_634, cover)

        date_raw = box.xpath("string(.//p[contains(@class,'text')])").strip()
        m_date = re.search(r"(\d{4}-\d{2}-\d{2})", date_raw)
        date_str = m_date.group(1) if m_date else today_str()

        out.append(
            {
                "url": url,
                "title": title,
                "cover": cover,
                "date": date_str,
                "category_hint": category_hint,
                "rank": idx,
            }
        )
    return out


def scrape_chinese(config: dict[str, Any], proxy: str | None = None) -> list[dict[str, Any]]:
    """从 634.tv 抓取最新国产（探花 / 网黄 / 大瓜 / 传媒精品），按当天往后倒序排。"""
    proxies = {"http": proxy, "https": proxy} if proxy else None
    watchlist = config.get("cn_watchlist", [])
    block_keywords = config.get("cn_block_keywords", [])

    collected: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    batch_ts = iso_now()

    def grab(url: str, hint: str = "", rank_base: int = 0, limit: int = 40):
        try:
            r = c_req.get(url, impersonate="chrome124", proxies=proxies, timeout=18)
            if r.status_code != 200:
                return
            cards = _parse_634_page(r.text, category_hint=hint)
            for idx, c in enumerate(cards[:limit]):
                if c["url"] in seen_urls:
                    continue
                seen_urls.add(c["url"])
                c["rank"] = rank_base + idx
                collected.append(c)
        except Exception as exc:
            print(f"[634.tv] 跳过 {url}: {exc}")

    # 1. 634.tv 国产最新前 6 页（覆盖大量当天与近期最新探花/网黄/大瓜）
    for page_no in range(1, 7):
        u = f"{BASE_634}/index.php/vod/type/id/5.html" if page_no == 1 else f"{BASE_634}/index.php/vod/type/id/5/page/{page_no}.html"
        grab(u, hint="", rank_base=(page_no - 1) * 40, limit=40)

    # 2. 634.tv 麻豆/国产传媒精品前 2 页
    for page_no in range(1, 3):
        u = f"{BASE_634}/index.php/vod/type/id/1.html" if page_no == 1 else f"{BASE_634}/index.php/vod/type/id/1/page/{page_no}.html"
        grab(u, hint="传媒精品", rank_base=300 + (page_no - 1) * 40, limit=36)

    # 3. 定向专题补抓：高质量探花、顶流网黄、吃瓜大瓜
    topic_queries = [
        ("探花", "探花", 24),
        ("杏吧", "探花", 18),
        ("吃瓜", "大瓜", 20),
        ("大瓜", "大瓜", 20),
        ("泄密", "大瓜", 20),
        ("糖心", "网黄", 24),
        ("网红", "网黄", 20),
        ("玩偶", "网黄", 12),
    ]
    for idx_q, (kw, hint, lim) in enumerate(topic_queries):
        grab(
            f"{BASE_634}/index.php/vod/search.html?wd={quote(kw)}",
            hint=hint,
            rank_base=420 + idx_q * 30,
            limit=lim,
        )

    # 4. 如果用户关注了自定义国产博主，顺手定向搜一次
    for entry in watchlist[:10]:
        kw = entry["name"]
        grab(
            f"{BASE_634}/index.php/vod/search.html?wd={quote(kw)}",
            hint="",
            rank_base=260,
            limit=8,
        )

    # 5. 补充 51cg1.com 的探花精选 & 热门大瓜 & 必看大瓜，大幅丰富国产探花和大瓜片量
    cg_extra = [
        (f"{CG51_BASE}/category/thjx/", "探花", 50, 30),
        (f"{CG51_BASE}/category/thjx/2/", "探花", 90, 25),
        (f"{CG51_BASE}/category/rdsj/", "大瓜", 60, 30),
        (f"{CG51_BASE}/category/bkdg/", "大瓜", 110, 25),
    ]
    for u51, hint51, rb51, lim51 in cg_extra:
        try:
            r51 = c_req.get(u51, impersonate="chrome124", proxies=proxies, timeout=16)
            if r51.status_code == 200:
                for it in parse_51cg_articles(r51.text, hint51, rank_base=rb51)[:lim51]:
                    if it["url"] in seen_urls:
                        continue
                    seen_urls.add(it["url"])
                    collected.append(
                        {
                            "url": it["url"],
                            "title": it["title"],
                            "cover": it["cover"],
                            "cover_cipher": "51cg",
                            "source": "51CG",
                            "date": it["date"],
                            "category_hint": hint51,
                            "rank": it["rank"],
                        }
                    )
        except Exception as exc:
            print(f"[51CG-CN] 跳过 {u51}: {exc}")

    final_items: list[dict[str, Any]] = []
    seen_titles: set[str] = set()

    for item in collected:
        title = item["title"]
        if not item["cover"]:
            continue
        if contains_any_keyword(title, block_keywords):
            continue

        norm_t = normalize_text(title)
        if norm_t in seen_titles:
            continue
        seen_titles.add(norm_t)

        category = _classify_cn_item(title, hint=item["category_hint"])
        matched_watch = match_actress_list(title, watchlist)
        is_watchlist = len(matched_watch) > 0

        actors = list(matched_watch)
        for a in _extract_cn_creator(title):
            if a not in actors:
                actors.append(a)

        reason = "我的关注" if is_watchlist else category

        final_items.append(
            {
                "id": make_item_id("cn", item["url"]),
                "region": "cn",
                "code": "",
                "title": title,
                "url": item["url"],
                "cover": item["cover"],
                "cover_fallback": "",
                "cover_cipher": item.get("cover_cipher", ""),
                "preview_video": "",
                "preview_frames": [],
                "source": item.get("source", "634.tv"),
                "studio": category,
                "actors": actors[:3],
                "is_watchlist": is_watchlist,
                "reason": reason,
                "quality": "HD",
                "duration": "",
                "duration_sec": 0,
                "views": 0,
                "likes": 0,
                "date": item["date"],
                "published_at": f"{item['date']}T12:00:00+08:00" if item["date"] != today_str() else batch_ts,
                "sort_rank": item["rank"],
            }
        )

    final_items.sort(key=lambda x: (x["date"], x["published_at"], -x["sort_rank"]), reverse=True)
    print(
        f"[634.tv] 国产保留 {len(final_items)} 部"
        f"（探花 {sum(1 for x in final_items if x['studio']=='探花')} / "
        f"网黄 {sum(1 for x in final_items if x['studio']=='网黄')} / "
        f"大瓜 {sum(1 for x in final_items if x['studio']=='大瓜')} / "
        f"传媒 {sum(1 for x in final_items if x['studio']=='传媒精品')}）"
    )
    return final_items
