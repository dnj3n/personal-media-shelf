"""欧美片抓取器：fapix.porn（主）+ Eporner 官方 API v2（补全个人高颜博主与 4K/1080p 厂牌全片）。
严格过滤：禁止预告片/半截片、禁止低于 12 分钟短残片、禁止低画质与重口杂片。
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from urllib.parse import quote, urljoin

from curl_cffi import requests as c_req
from lxml import html

from .common import (
    contains_any_keyword,
    format_duration,
    iso_now,
    make_item_id,
    match_actress_list,
    normalize_western_dedup_key,
    parse_duration_sec,
    parse_views_count,
    today_str,
)

FAPIX_BASE = "https://fapix.porn"


def _make_proxies(proxy: str | None) -> dict[str, str] | None:
    if not proxy:
        return None
    return {"http": proxy, "https": proxy}


def _match_studio(text: str, studios: list[dict[str, Any]]) -> str:
    low = text.lower()
    for st in studios:
        for alias in st.get("aliases", [st["name"]]):
            a = alias.lower().strip()
            if re.search(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", low):
                return st["name"]
    return ""


def _parse_fapix_cards(
    html_text: str,
    default_studio: str = "",
    default_actor: str = "",
    batch_ts: str = "",
) -> list[dict[str, Any]]:
    doc = html.fromstring(html_text)
    cards = doc.xpath("//div[contains(@class,'video') and @vkey]")
    items: list[dict[str, Any]] = []
    pub_ts = batch_ts or iso_now()
    for idx, card in enumerate(cards):
        a_el = card.xpath(".//a[contains(@href, '/video/')][1]")
        if not a_el:
            continue
        href = a_el[0].get("href", "").strip()
        url = urljoin(FAPIX_BASE, href)

        img_el = a_el[0].xpath(".//img[1]")
        cover = ""
        if img_el:
            raw_src = (img_el[0].get("data-src") or img_el[0].get("src") or "").strip()
            if raw_src:
                cover = urljoin(FAPIX_BASE, raw_src)

        title = card.xpath("string(.//div[contains(@class,'title')])").strip() or a_el[0].get("alt", "").strip()
        if not title:
            continue

        actors = [x.strip() for x in card.xpath(".//div[contains(@class,'model-name')]/text()") if x.strip()]
        if default_actor and default_actor not in actors:
            actors.insert(0, default_actor)

        dur_text = card.xpath("string(.//span[contains(@class,'column-time')]//span)").strip()
        dur_sec = parse_duration_sec(dur_text)

        views_text = card.xpath("string(.//span[contains(@class,'colum-views')]//span)").strip()
        views = parse_views_count(views_text)

        tr_path = (card.get("data-tr") or "").strip()
        preview_video = urljoin(FAPIX_BASE, f"{tr_path}.mp4") if tr_path else ""

        items.append(
            {
                "url": url,
                "cover": cover,
                "preview_video": preview_video,
                "preview_frames": [],
                "title": title,
                "actors": actors,
                "studio_hint": default_studio,
                "duration_sec": dur_sec,
                "duration": format_duration(dur_sec) or dur_text,
                "views": views,
                "quality": "1080p",
                "source": "Fapix",
                "date": today_str(),
                "published_at": pub_ts,
                "rank": idx,
            }
        )
    return items


def _fetch_fapix(config: dict[str, Any], proxy: str | None) -> list[dict[str, Any]]:
    proxies = _make_proxies(proxy)
    watchlist = config.get("west_watchlist", [])
    studios = config.get("west_curated_studios", [])
    creators = config.get("west_curated_creators", [])

    collected: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    batch_ts = iso_now()

    def grab(url: str, studio_hint: str = "", actor_hint: str = "", limit: int = 12, rank_base: int = 0):
        try:
            r = c_req.get(url, impersonate="chrome124", proxies=proxies, timeout=16)
            if r.status_code != 200 or "Error 404" in r.text[:2500]:
                return
            cards = _parse_fapix_cards(r.text, default_studio=studio_hint, default_actor=actor_hint, batch_ts=batch_ts)
            for idx, c in enumerate(cards[:limit]):
                if c["url"] in seen_urls:
                    continue
                seen_urls.add(c["url"])
                c["rank"] = rank_base + idx
                collected.append(c)
        except Exception as exc:
            print(f"[Fapix] 跳过 {url}: {exc}")

    # 1. Fapix 真正最新更新（前 5 页）& Beautiful HD 精品区（前 3 页）
    for pno in range(1, 6):
        u = f"{FAPIX_BASE}/videos/latest" if pno == 1 else f"{FAPIX_BASE}/videos/latest?page={pno}"
        grab(u, limit=24, rank_base=(pno - 1) * 25)
    for pno in range(1, 4):
        u = f"{FAPIX_BASE}/hq-porn" if pno == 1 else f"{FAPIX_BASE}/hq-porn?page={pno}"
        grab(u, limit=24, rank_base=140 + (pno - 1) * 25)

    # 2. 用户偏好的顶级厂牌（Vixen / Blacked / Deeper / Tushy / Slayed / 唯美大厂）
    for st in studios:
        slug = st.get("slug") or st["name"].lower().replace(" ", "-")
        grab(f"{FAPIX_BASE}/studio/{quote(slug)}", studio_hint=st["name"], limit=16, rank_base=240)

    # 3. 用户的欧美关注名单（Comatozze / Reislin / Jia Lissa / Kenzie Reeves / Little Angel 等）
    for entry in watchlist:
        name = entry["name"]
        grab(f"{FAPIX_BASE}/model/{quote(name.lower())}", actor_hint=name, limit=10, rank_base=300)

    # 4. 精选个人高颜博主扩展池（全量 18 位）
    for creator in creators:
        grab(f"{FAPIX_BASE}/model/{quote(creator.lower())}", actor_hint=creator, limit=6, rank_base=360)

    print(f"[Fapix] 原始抓取 {len(collected)} 部")
    return collected


def _fetch_eporner_api(config: dict[str, Any], proxy: str | None) -> list[dict[str, Any]]:
    """使用 Eporner 官方 v2 JSON API（lq=0 严禁低画质，order=latest），补足个人高颜值博主与 1080p/4K 厂牌全片。"""
    proxies = _make_proxies(proxy)
    watchlist = config.get("west_watchlist", [])
    studios = config.get("west_curated_studios", [])
    creators = config.get("west_curated_creators", [])

    queries: list[tuple[str, str, str, int]] = []
    # (搜索词, studio_hint, actor_hint, per_page)
    for entry in watchlist:
        queries.append((entry["name"], "", entry["name"], 10))
    for st in studios:
        queries.append((st["name"], st["name"], "", 12))
    for cr in creators:
        queries.append((cr, "", cr, 8))

    collected: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    for q, studio_hint, actor_hint, per_page in queries:
        api_url = (
            "https://www.eporner.com/api/v2/video/search/"
            f"?query={quote(q)}&per_page={per_page}&page=1&thumbsize=big&order=latest&lq=0&format=json"
        )
        try:
            r = c_req.get(api_url, impersonate="chrome124", proxies=proxies, timeout=15)
            if r.status_code != 200:
                continue
            data = r.json()
            for v in data.get("videos", []):
                url = v.get("url", "").strip()
                if not url or url in seen_urls:
                    continue
                seen_urls.add(url)

                title = (v.get("title") or "").strip()
                dur_sec = int(v.get("length_sec") or 0)
                thumb = (v.get("default_thumb") or {}).get("src") or ""
                all_thumbs = [t.get("src", "") for t in (v.get("thumbs") or []) if t.get("src")]
                # 均匀抽取最多 8 张全片关键帧用于丝滑轮播预览
                if len(all_thumbs) > 8:
                    step = len(all_thumbs) / 8
                    preview_frames = [all_thumbs[int(i * step)] for i in range(8)]
                else:
                    preview_frames = all_thumbs
                added = (v.get("added") or "").strip()
                # 解析 '2026-12-29 11:43:12' -> '2026-12-29'
                date_str = today_str()
                pub_iso = iso_now()
                if added:
                    try:
                        dt = datetime.strptime(added[:19], "%Y-%m-%d %H:%M:%S")
                        date_str = dt.strftime("%Y-%m-%d")
                        pub_iso = dt.strftime("%Y-%m-%dT%H:%M:%S+08:00")
                    except ValueError:
                        pass

                # 画质判断：标题带 4K/2160p 标 4K，否则 API lq=0 保证至少 720p/1080p
                quality = "4K" if re.search(r"\b(4k|2160p)\b", title, re.I) else "1080p"

                actors = [actor_hint] if actor_hint else []
                collected.append(
                    {
                        "url": url,
                        "cover": thumb,
                        "preview_video": "",
                        "preview_frames": preview_frames,
                        "title": title,
                        "actors": actors,
                        "studio_hint": studio_hint,
                        "keywords": v.get("keywords", ""),
                        "duration_sec": dur_sec,
                        "duration": format_duration(dur_sec),
                        "views": int(v.get("views") or 0),
                        "rate": float(v.get("rate") or 0),
                        "quality": quality,
                        "source": "Eporner",
                        "date": date_str,
                        "published_at": pub_iso,
                        "rank": 50,
                    }
                )
        except Exception as exc:
            print(f"[Eporner] 查询 {q!r} 跳过: {exc}")

    print(f"[Eporner] 原始抓取 {len(collected)} 部")
    return collected


def scrape_western(config: dict[str, Any], proxy: str | None = None) -> list[dict[str, Any]]:
    """合并 Fapix + Eporner，执行硬过滤（去预告、去短残片、去低画质、去重口）与跨站去重。"""
    watchlist = config.get("west_watchlist", [])
    studios = config.get("west_curated_studios", [])
    creators = config.get("west_curated_creators", [])
    block_keywords = config.get("west_block_keywords", [])
    min_dur = int(config.get("west_min_duration_sec", 720))

    creator_entries = [{"name": c, "aliases": [c.lower()]} for c in creators]

    raw_fapix = _fetch_fapix(config, proxy)
    raw_eporner = _fetch_eporner_api(config, proxy)

    # Fapix 优先，其次 Eporner
    all_raw = raw_fapix + raw_eporner

    dedup_seen: set[str] = set()
    final_items: list[dict[str, Any]] = []

    for item in all_raw:
        title = item["title"]
        dur_sec = item["duration_sec"]

        # 硬过滤 1：剔除低于 12 分钟的短残片 / 预告片
        if dur_sec < min_dur:
            continue

        # 硬过滤 2：剔除明确预告/剪辑/重口/低质杂片
        check_blob = f"{title} {item.get('keywords', '')}"
        if contains_any_keyword(check_blob, block_keywords):
            continue

        # 硬过滤 3：Eporner 评分太低的片剔除
        if item["source"] == "Eporner" and 0 < item.get("rate", 0) < 3.4:
            continue

        actor_blob = f"{title} {' '.join(item.get('actors', []))} {item.get('keywords', '')}"
        matched_watch = match_actress_list(actor_blob, watchlist)
        matched_creators = match_actress_list(actor_blob, creator_entries)
        matched_studio = _match_studio(f"{title} {item.get('studio_hint', '')} {item.get('keywords', '')}", studios)
        if not matched_studio and item.get("studio_hint"):
            matched_studio = item["studio_hint"]

        is_watchlist = len(matched_watch) > 0
        is_curated = bool(matched_studio or matched_creators)

        # Fapix 的 /hq-porn 和 /videos/latest 如果观看量极高（>= 20万）且非黑名单，也作为高颜值精选保留
        is_fapix_hot = item["source"] == "Fapix" and item.get("views", 0) >= 200_000

        # 非名单且非精选厂牌/个人博主且非 Fapix 高赞，直接过滤掉
        if not is_watchlist and not is_curated and not is_fapix_hot:
            continue

        # 防止 Eporner 搜 "vixen" 搜出名字叫 "Vixen Vogel" 的杂片：若仅靠 studio_hint 命中但标题里是人名误匹配
        if item["source"] == "Eporner" and not is_watchlist and not matched_creators:
            if matched_studio == "Vixen" and "vixen vogel" in title.lower():
                continue

        # 合并展示的演员/博主名
        display_actors: list[str] = []
        for a in matched_watch + matched_creators + item.get("actors", []):
            if a and a not in display_actors:
                display_actors.append(a)

        # 跨站去重（Fapix 在前，自动优先保留 Fapix 直链）
        dedup_key = normalize_western_dedup_key(title, display_actors)
        if dedup_key in dedup_seen:
            continue
        dedup_seen.add(dedup_key)

        if is_watchlist:
            reason = "我的名单"
        elif matched_studio:
            reason = f"{matched_studio} 精品"
        elif matched_creators:
            reason = "高颜个人向"
        else:
            reason = "Fapix 高清精选"

        final_items.append(
            {
                "id": make_item_id("west", item["url"]),
                "region": "west",
                "code": "",
                "title": title,
                "url": item["url"],
                "cover": item["cover"],
                "cover_fallback": "",
                "preview_video": item.get("preview_video", ""),
                "preview_frames": item.get("preview_frames", []),
                "source": item["source"],
                "studio": matched_studio,
                "actors": display_actors[:4],
                "is_watchlist": is_watchlist,
                "reason": reason,
                "quality": item.get("quality", "1080p"),
                "duration": item["duration"],
                "duration_sec": dur_sec,
                "views": item.get("views", 0),
                "likes": 0,
                "date": item["date"],
                "published_at": item["published_at"],
                "sort_rank": item.get("rank", 50),
            }
        )

    # 按日期新->旧，同日名单优先 + 排序靠前优先
    final_items.sort(key=lambda x: (x["date"], x["published_at"], 1 if x["is_watchlist"] else 0, -x["sort_rank"]), reverse=True)
    print(
        f"[Western] 过滤去重后保留 {len(final_items)} 部"
        f"（Fapix {sum(1 for x in final_items if x['source']=='Fapix')} / "
        f"Eporner {sum(1 for x in final_items if x['source']=='Eporner')} / "
        f"名单命中 {sum(1 for x in final_items if x['is_watchlist'])}）"
    )
    return final_items
