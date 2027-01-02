"""OnlyFans & 微密圈/维密高质资源抓取器：
1) PornTrex.com：实时最新 1080p/4K OnlyFans 完整片 + 华语顶流 OF（玩偶姐姐/台北娜娜/柚子猫/NicoLove）+ 维密内衣美学（带 98KB 高清 preview.jpg + 8 帧原地预览）
2) 51cg1.com：微密圈 / 维密 / 华语 OF / 高颜值软萌福利姬（自动剔除 ad-card 广告，封面标注 cover_cipher='51cg' 由前端 WebCrypto 实时解密超清原图）
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote, urljoin

from curl_cffi import requests as c_req
from lxml import html

from .common import (
    TZ_SHANGHAI,
    contains_any_keyword,
    format_duration,
    iso_now,
    make_item_id,
    match_actress_list,
    normalize_text,
    parse_duration_sec,
    parse_views_count,
    today_str,
)

PTX_BASE = "https://www.porntrex.com"
CG51_BASE = "https://51cg1.com"


def _parse_relative_age_to_date(age_text: str) -> str:
    """将 PornTrex 的 '20 minutes ago' / '3 days ago' / '2 weeks ago' 转为精确 YYYY-MM-DD。"""
    now = datetime.now(TZ_SHANGHAI)
    s = (age_text or "").strip().lower()
    if not s or "minute" in s or "hour" in s or "today" in s or "second" in s:
        return now.strftime("%Y-%m-%d")
    m = re.search(r"(\d+)\s*(day|week|month|year)", s)
    if not m:
        return now.strftime("%Y-%m-%d")
    val = int(m.group(1))
    unit = m.group(2)
    days = val if unit == "day" else (val * 7 if unit == "week" else (val * 30 if unit == "month" else val * 365))
    return (now - timedelta(days=days)).strftime("%Y-%m-%d")


def _parse_porntrex_cards(html_text: str, subcat: str, actor_hint: str = "", rank_base: int = 0) -> list[dict[str, Any]]:
    doc = html.fromstring(html_text)
    cards = doc.xpath("//div[contains(@class,'video-item') and @data-item-id]")
    items: list[dict[str, Any]] = []
    batch_ts = iso_now()

    for idx, card in enumerate(cards):
        a_el = card.xpath(".//a[contains(@href, '/video/')][1]")
        if not a_el:
            continue
        url = urljoin(PTX_BASE, (a_el[0].get("href") or "").strip())
        title = (card.xpath("string(.//p[contains(@class,'inf')]//a)").strip() or a_el[0].get("title") or "").strip()
        if not title:
            continue

        img_el = card.xpath(".//img[contains(@class,'cover')][1]")
        small_cover = ""
        if img_el:
            raw = (img_el[0].get("data-src") or img_el[0].get("src") or "").strip()
            if raw.startswith("//"):
                raw = "https:" + raw
            small_cover = raw.split("?")[0]
        if not small_cover:
            continue

        # 升级 300x168/1.jpg (7KB) -> preview.jpg (98KB 超清大封面！)
        hd_cover = re.sub(r"/\d+x\d+/\d+\.jpg$", "/preview.jpg", small_cover)

        # 提取全片多帧截图用于原地轮播预览
        raw_frames = []
        for li in card.xpath(".//ul[contains(@class,'screenshots-list')]//li[@data-src]"):
            fsrc = (li.get("data-src") or "").strip()
            if fsrc.startswith("//"):
                fsrc = "https:" + fsrc
            if fsrc:
                raw_frames.append(fsrc)
        if len(raw_frames) > 8:
            step = len(raw_frames) / 8
            preview_frames = [raw_frames[int(i * step)] for i in range(8)]
        else:
            preview_frames = raw_frames

        dur_text = card.xpath("string(.//div[contains(@class,'durations')])").strip()
        dur_sec = parse_duration_sec(dur_text)
        quality = card.xpath("string(.//span[contains(@class,'quality')])").strip() or "1080p"
        views_text = card.xpath("string(.//div[contains(@class,'viewsthumb')])").strip()
        views = parse_views_count(re.sub(r"[^0-9kmKM.]", "", views_text))

        age_text = card.xpath("string(.//ul[contains(@class,'list-unstyled')]/li[1])").strip()
        date_str = _parse_relative_age_to_date(age_text)

        items.append(
            {
                "url": url,
                "title": title,
                "cover": hd_cover,
                "cover_fallback": small_cover,
                "cover_cipher": "",
                "preview_video": "",
                "preview_frames": preview_frames,
                "source": "PornTrex",
                "subcat": subcat,
                "actor_hint": actor_hint,
                "quality": quality,
                "duration_sec": dur_sec,
                "duration": format_duration(dur_sec) or dur_text,
                "views": views,
                "date": date_str,
                "published_at": f"{date_str}T12:00:00+08:00" if date_str != today_str() else batch_ts,
                "rank": rank_base + idx,
            }
        )
    return items


def parse_51cg_articles(html_text: str, subcat: str, rank_base: int = 0) -> list[dict[str, Any]]:
    """通用 51cg1.com 文章列表解析器（自动剔除全部 ad-card 广告与 .gif 广告图）。"""
    doc = html.fromstring(html_text)
    articles = doc.xpath("//article")
    items: list[dict[str, Any]] = []
    batch_ts = iso_now()

    for idx, art in enumerate(articles):
        # 剔除广告卡片
        if art.xpath(".//*[starts-with(@id,'ad-card')]"):
            continue
        a_el = art.xpath(".//a[contains(@href,'/archives/')][1]")
        if not a_el:
            continue
        href = (a_el[0].get("href") or "").strip()
        url = urljoin(CG51_BASE, href)

        title = (
            art.xpath("string(.//h2)").strip()
            or art.xpath("string(.//h3)").strip()
            or art.xpath("string(.//*[contains(@class,'post-card-title')])").strip()
            or " ".join(a_el[0].itertext()).strip()
        )
        title = re.sub(r"\s+", " ", title).strip()
        # 过滤广告文案
        if not title or len(title) < 5 or any(ad in title for ad in ["博彩", "澳门", "棋牌", "开云", "彩票", "APP下载", "官方网址"]):
            continue

        bg_urls = art.xpath(".//*[@x-bg-loader-url]/@x-bg-loader-url")
        if not bg_urls:
            continue
        cover = bg_urls[0].strip()
        if not cover or cover.lower().endswith(".gif"):
            continue

        date_meta = art.xpath("string(.//meta[@itemprop='dateModified']/@content)").strip()
        m_d = re.search(r"(\d{4}-\d{2}-\d{2})", date_meta)
        date_str = m_d.group(1) if m_d else today_str()

        items.append(
            {
                "url": url,
                "title": title,
                "cover": cover,
                "cover_fallback": "",
                "cover_cipher": "51cg",
                "preview_video": "",
                "preview_frames": [],
                "source": "51CG",
                "subcat": subcat,
                "actor_hint": "",
                "quality": "HD",
                "duration_sec": 0,
                "duration": "",
                "views": 0,
                "date": date_str,
                "published_at": date_meta[:19] + "+08:00" if len(date_meta) >= 19 else batch_ts,
                "rank": rank_base + idx,
            }
        )
    return items


def _classify_of_subcat(title: str, default_subcat: str) -> str:
    low = title.lower()
    if any(k in low for k in ["微密", "维密", "weimi", "抖音网红", "快手网红", "私拍", "福利姬"]):
        return "微密/维密"
    if any(k in low for k in ["hongkongdoll", "玩偶", "yuzukitty", "柚子猫", "nana", "台北娜娜", "nicolove", "御梦子", "米娜", "小桃", "chinese", "asian", "糖心", "亚裔"]):
        return "华语OF"
    if any(k in low for k in ["victoria", "lingerie", "stockings", "维密内衣"]):
        return "维密内衣"
    return default_subcat or "欧美OF"


def scrape_onlyfans_weimi(config: dict[str, Any], proxy: str | None = None) -> list[dict[str, Any]]:
    """抓取 OnlyFans（欧美 + 华语顶流）与微密圈/维密高质资源，严控质量与广告过滤。"""
    proxies = {"http": proxy, "https": proxy} if proxy else None
    of_watchlist = config.get("of_watchlist", [])
    west_block = config.get("west_block_keywords", [])
    cn_block = config.get("cn_block_keywords", [])

    raw_items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    def add_batch(batch: list[dict[str, Any]], limit: int = 80):
        for it in batch[:limit]:
            if it["url"] in seen_urls:
                continue
            seen_urls.add(it["url"])
            raw_items.append(it)

    # ---------- 1. PornTrex 实时最新 OnlyFans + 华语顶流 OF + 维密内衣 ----------
    ptx_sources = [
        (f"{PTX_BASE}/tags/onlyfans/", "欧美OF", "", 0, 120),
        (f"{PTX_BASE}/tags/lingerie/", "维密内衣", "", 150, 40),
        (f"{PTX_BASE}/search/hongkongdoll/", "华语OF", "HongKongDoll", 200, 20),
        (f"{PTX_BASE}/search/nana-taipei/", "华语OF", "台北娜娜", 230, 18),
        (f"{PTX_BASE}/search/yuzukitty/", "华语OF", "柚子猫", 260, 15),
        (f"{PTX_BASE}/search/nicolove/", "华语OF", "NicoLove", 280, 12),
        (f"{PTX_BASE}/search/sweetie-fox/", "欧美OF", "Sweetie Fox", 300, 15),
        (f"{PTX_BASE}/search/eva-elfie/", "欧美OF", "Eva Elfie", 320, 15),
        (f"{PTX_BASE}/search/octokuro/", "欧美OF", "Octokuro", 340, 12),
    ]
    for url, subcat, actor_hint, rank_base, lim in ptx_sources:
        try:
            r = c_req.get(url, impersonate="chrome124", proxies=proxies, timeout=18)
            if r.status_code == 200:
                add_batch(_parse_porntrex_cards(r.text, subcat, actor_hint, rank_base), limit=lim)
        except Exception as exc:
            print(f"[PornTrex] 跳过 {url}: {exc}")

    # ---------- 2. 51cg1 微密圈 / 维密 / 华语 OnlyFans / 高颜软萌甜妹 / 网黄合集 ----------
    cg_sources = [
        (f"{CG51_BASE}/search/{quote('微密')}/", "微密/维密", 10, 25),
        (f"{CG51_BASE}/search/{quote('微密')}/2/", "微密/维密", 40, 25),
        (f"{CG51_BASE}/search/{quote('维密')}/", "微密/维密", 70, 20),
        (f"{CG51_BASE}/search/{quote('onlyfans')}/", "华语OF", 15, 25),
        (f"{CG51_BASE}/search/{quote('onlyfans')}/2/", "华语OF", 45, 25),
        (f"{CG51_BASE}/category/whhj/", "微密/维密", 20, 30),
        (f"{CG51_BASE}/category/whhj/2/", "微密/维密", 55, 30),
        (f"{CG51_BASE}/category/jpll/", "微密/维密", 30, 30),
        (f"{CG51_BASE}/category/whhl/", "微密/维密", 90, 25),
    ]
    for url, subcat, rank_base, lim in cg_sources:
        try:
            r = c_req.get(url, impersonate="chrome124", proxies=proxies, timeout=16)
            if r.status_code == 200:
                add_batch(parse_51cg_articles(r.text, subcat, rank_base), limit=lim)
        except Exception as exc:
            print(f"[51CG-OF] 跳过 {url}: {exc}")

    # ---------- 3. 过滤、打标与去重 ----------
    final_items: list[dict[str, Any]] = []
    seen_titles: set[str] = set()

    for it in raw_items:
        title = it["title"]
        # PornTrex 过滤短预告片（OF 完整精剪保底 8 分钟=480s，且严禁重口/低质）
        if it["source"] == "PornTrex":
            if 0 < it["duration_sec"] < 480:
                continue
            if contains_any_keyword(title, west_block):
                continue
        else:
            if contains_any_keyword(title, cn_block):
                continue

        norm_t = normalize_text(title)
        if not norm_t or norm_t in seen_titles:
            continue
        seen_titles.add(norm_t)

        subcat = _classify_of_subcat(title, it["subcat"])
        matched_watch = match_actress_list(f"{title} {it['actor_hint']}", of_watchlist)
        is_watchlist = len(matched_watch) > 0

        actors = list(matched_watch)
        if it["actor_hint"] and it["actor_hint"] not in actors:
            actors.append(it["actor_hint"])
        if not actors and it["source"] == "51CG":
            # 提取常见博主名，如 '抖音网红 酷野 微密圈...' -> 酷野
            m_name = re.search(r"(?:抖音网红|超人气网黄|福利姬|微密圈|推特网红|网红|女神|博主)\s+([^\s，,。]{2,10})", title)
            if m_name:
                actors.append(m_name.group(1))

        final_items.append(
            {
                "id": make_item_id("of", it["url"]),
                "region": "of",
                "code": "",
                "title": title,
                "url": it["url"],
                "cover": it["cover"],
                "cover_fallback": it.get("cover_fallback", ""),
                "cover_cipher": it.get("cover_cipher", ""),
                "preview_video": it.get("preview_video", ""),
                "preview_frames": it.get("preview_frames", []),
                "source": it["source"],
                "studio": subcat,
                "actors": actors[:3],
                "is_watchlist": is_watchlist,
                "reason": "我的关注" if is_watchlist else subcat,
                "quality": it["quality"],
                "duration": it["duration"],
                "duration_sec": it["duration_sec"],
                "views": it["views"],
                "likes": 0,
                "date": it["date"],
                "published_at": it["published_at"],
                "sort_rank": it["rank"],
            }
        )

    final_items.sort(key=lambda x: (x["date"], x["published_at"], -x["sort_rank"]), reverse=True)
    print(
        f"[OF·微密] 保留 {len(final_items)} 部"
        f"（微密/维密 {sum(1 for x in final_items if x['studio']=='微密/维密')} / "
        f"华语OF {sum(1 for x in final_items if x['studio']=='华语OF')} / "
        f"欧美OF {sum(1 for x in final_items if x['studio']=='欧美OF')} / "
        f"维密内衣 {sum(1 for x in final_items if x['studio']=='维密内衣')}）"
    )
    return final_items
