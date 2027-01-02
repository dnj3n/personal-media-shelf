"""欧美片抓取器（严格真最新排序 + 防老片重发引擎）：
1) Fapix（主）：只抓原生 /videos/latest、/hq-porn/latest、/studio/<slug>/latest 与名单 /model/<name>/latest
2) PornTrex（高清厂牌补充）：抓 /tags/vixen、blacked、deeper、tushy、slayed 实时最新（带 98KB 高清封面 + 8 帧预览），强力拦截如 Blacked.16.04.25 等老片重传！
3) Eporner 官方 API v2（补充个人高颜博主最新）：order=latest + 近 60 天硬截断 + 防老片重发引擎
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
    is_old_reupload,
    iso_now,
    make_item_id,
    match_actress_list,
    normalize_western_dedup_key,
    now_shanghai,
    parse_duration_sec,
    parse_relative_age_to_dt,
    parse_views_count,
    today_str,
)

FAPIX_BASE = "https://fapix.porn"
PTX_BASE = "https://www.porntrex.com"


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
    rank_base: int = 0,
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
                "cover_fallback": "",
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
                "age_mins": rank_base + idx * 5,  # 按网站最新顺序微距排开，绝不被乱序覆盖
                "rank": rank_base + idx,
            }
        )
    return items


def _fetch_fapix_latest(config: dict[str, Any], proxy: str | None) -> list[dict[str, Any]]:
    """严格只抓 Fapix 的 /latest 路由，确保名单外完全按网站最近更新排序。"""
    proxies = _make_proxies(proxy)
    watchlist = config.get("west_watchlist", [])
    studios = config.get("west_curated_studios", [])

    collected: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    batch_ts = iso_now()

    def grab(url: str, studio_hint: str = "", actor_hint: str = "", limit: int = 24, rank_base: int = 0):
        try:
            r = c_req.get(url, impersonate="chrome124", proxies=proxies, timeout=16)
            if r.status_code != 200 or "Error 404" in r.text[:2500]:
                return
            cards = _parse_fapix_cards(
                r.text,
                default_studio=studio_hint,
                default_actor=actor_hint,
                batch_ts=batch_ts,
                rank_base=rank_base,
            )
            for c in cards[:limit]:
                if c["url"] in seen_urls:
                    continue
                seen_urls.add(c["url"])
                collected.append(c)
        except Exception as exc:
            print(f"[Fapix] 跳过 {url}: {exc}")

    # 1. 全站最新更新（前 6 页，严格原生最近更新顺序！）
    for pno in range(1, 7):
        u = f"{FAPIX_BASE}/videos/latest" if pno == 1 else f"{FAPIX_BASE}/videos/latest?page={pno}"
        grab(u, limit=24, rank_base=(pno - 1) * 30)

    # 2. Beautiful HD 高画质专区原生最新（前 4 页）
    for pno in range(1, 5):
        u = f"{FAPIX_BASE}/hq-porn/latest" if pno == 1 else f"{FAPIX_BASE}/hq-porn/latest?page={pno}"
        grab(u, limit=24, rank_base=200 + (pno - 1) * 30)

    # 3. 顶流美学厂牌原生 /latest（Vixen/Blacked/Deeper/Tushy/Slayed 等）
    for idx_s, st in enumerate(studios):
        slug = st.get("slug") or st["name"].lower().replace(" ", "-")
        grab(f"{FAPIX_BASE}/studio/{quote(slug)}/latest", studio_hint=st["name"], limit=12, rank_base=360 + idx_s * 15)

    # 4. 用户的欧美关注名单原生 /latest（仅限关注名单）
    for idx_w, entry in enumerate(watchlist):
        name = entry["name"]
        grab(f"{FAPIX_BASE}/model/{quote(name.lower())}/latest", actor_hint=name, limit=6, rank_base=520 + idx_w * 10)

    print(f"[Fapix-Latest] 原始抓取 {len(collected)} 部")
    return collected


def _fetch_porntrex_studios_latest(config: dict[str, Any], proxy: str | None) -> list[dict[str, Any]]:
    """从 PornTrex 抓顶流欧美厂牌最近更新（带精确小时/天时间戳 + 98KB 高清封面 + 8 帧预览），用于补强高画质真新作。"""
    proxies = _make_proxies(proxy)
    studio_tags = [
        ("Vixen", "vixen", 24),
        ("Blacked", "blacked", 24),
        ("Deeper", "deeper", 24),
        ("Tushy", "tushy", 18),
        ("Slayed", "slayed", 18),
        ("Blacked Raw", "blacked-raw", 18),
        ("Bellesa", "bellesa", 18),
        ("Nubile Films", "nubile-films", 18),
        ("SexArt", "sexart", 15),
    ]
    collected: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    for studio_name, slug, lim in studio_tags:
        url = f"{PTX_BASE}/tags/{slug}/"
        try:
            r = c_req.get(url, impersonate="chrome124", proxies=proxies, timeout=16)
            if r.status_code != 200:
                continue
            doc = html.fromstring(r.text)
            cards = doc.xpath("//div[contains(@class,'video-item') and @data-item-id]")
            for idx, card in enumerate(cards[:lim]):
                a_el = card.xpath(".//a[contains(@href, '/video/')][1]")
                if not a_el:
                    continue
                vurl = urljoin(PTX_BASE, (a_el[0].get("href") or "").strip())
                if vurl in seen_urls:
                    continue
                seen_urls.add(vurl)

                title = (card.xpath("string(.//p[contains(@class,'inf')]//a)").strip() or a_el[0].get("title") or "").strip()
                if not title:
                    continue

                age_text = card.xpath("string(.//ul[contains(@class,'list-unstyled')]/li[1])").strip()
                date_str, pub_iso, age_mins = parse_relative_age_to_dt(age_text)
                # 只留近 45 天内的真新更新（超过 45 天不混进最近更新）
                if age_mins > 45 * 1440:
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
                hd_cover = re.sub(r"/\d+x\d+/\d+\.jpg$", "/preview.jpg", small_cover)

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

                collected.append(
                    {
                        "url": vurl,
                        "cover": hd_cover,
                        "cover_fallback": small_cover,
                        "preview_video": "",
                        "preview_frames": preview_frames,
                        "title": title,
                        "actors": [],
                        "studio_hint": studio_name,
                        "duration_sec": dur_sec,
                        "duration": format_duration(dur_sec) or dur_text,
                        "views": 0,
                        "quality": quality,
                        "source": "PornTrex",
                        "date": date_str,
                        "published_at": pub_iso,
                        "age_mins": age_mins,
                        "rank": 100 + idx,
                    }
                )
        except Exception as exc:
            print(f"[PornTrex-West] 跳过 {url}: {exc}")

    print(f"[PornTrex-West] 原始抓取 {len(collected)} 部")
    return collected


def _fetch_eporner_latest(config: dict[str, Any], proxy: str | None) -> list[dict[str, Any]]:
    """Eporner API v2 严格 order=latest，只取近 60 天内上传的高清长片，防止陈年老片混入。"""
    proxies = _make_proxies(proxy)
    watchlist = config.get("west_watchlist", [])
    studios = config.get("west_curated_studios", [])
    creators = config.get("west_curated_creators", [])

    cutoff_dt = now_shanghai() - timedelta(days=60)

    queries: list[tuple[str, str, str, int]] = []
    for entry in watchlist:
        queries.append((entry["name"], "", entry["name"], 8))
    for st in studios[:8]:
        queries.append((st["name"], st["name"], "", 10))
    for cr in creators[:12]:
        queries.append((cr, "", cr, 6))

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
            for v in r.json().get("videos", []):
                url = v.get("url", "").strip()
                if not url or url in seen_urls:
                    continue
                seen_urls.add(url)

                added = (v.get("added") or "").strip()
                if not added:
                    continue
                try:
                    dt = datetime.strptime(added[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ_SHANGHAI)
                except ValueError:
                    continue

                # 硬截断：名单之外只留近 60 天内的真新更新（名单内放宽至 180 天以防漏新作）
                max_age_days = 180 if actor_hint and any(w["name"] == actor_hint for w in watchlist) else 60
                if (now_shanghai() - dt).days > max_age_days:
                    continue

                title = (v.get("title") or "").strip()
                dur_sec = int(v.get("length_sec") or 0)
                thumb = (v.get("default_thumb") or {}).get("src") or ""
                all_thumbs = [t.get("src", "") for t in (v.get("thumbs") or []) if t.get("src")]
                if len(all_thumbs) > 8:
                    step = len(all_thumbs) / 8
                    preview_frames = [all_thumbs[int(i * step)] for i in range(8)]
                else:
                    preview_frames = all_thumbs

                quality = "4K" if re.search(r"\b(4k|2160p)\b", title, re.I) else "1080p"
                age_mins = max(1, int((now_shanghai() - dt).total_seconds() // 60))

                collected.append(
                    {
                        "url": url,
                        "cover": thumb,
                        "cover_fallback": "",
                        "preview_video": "",
                        "preview_frames": preview_frames,
                        "title": title,
                        "actors": [actor_hint] if actor_hint else [],
                        "studio_hint": studio_hint,
                        "keywords": v.get("keywords", ""),
                        "duration_sec": dur_sec,
                        "duration": format_duration(dur_sec),
                        "views": int(v.get("views") or 0),
                        "rate": float(v.get("rate") or 0),
                        "quality": quality,
                        "source": "Eporner",
                        "date": dt.strftime("%Y-%m-%d"),
                        "published_at": dt.isoformat(timespec="seconds"),
                        "age_mins": age_mins,
                        "rank": 200,
                    }
                )
        except Exception as exc:
            print(f"[Eporner] 查询 {q!r} 跳过: {exc}")

    print(f"[Eporner-Latest] 近60天真新片原始抓取 {len(collected)} 部")
    return collected


def scrape_western(config: dict[str, Any], proxy: str | None = None) -> list[dict[str, Any]]:
    """合并 Fapix 最新 + PornTrex 厂牌最新 + Eporner 最新：
    1. 严格剔除老片搬运翻新（2010~2025 年份/日戳/upscaled/classic 等）
    2. 严格剔除 <12 分钟短残片、预告片、重口杂片
    3. 名单之外严格按网站真实最近更新顺序倒序排！
    """
    watchlist = config.get("west_watchlist", [])
    studios = config.get("west_curated_studios", [])
    creators = config.get("west_curated_creators", [])
    block_keywords = config.get("west_block_keywords", [])
    min_dur = int(config.get("west_min_duration_sec", 720))

    creator_entries = [{"name": c, "aliases": [c.lower()]} for c in creators]

    raw_fapix = _fetch_fapix_latest(config, proxy)
    raw_ptx = _fetch_porntrex_studios_latest(config, proxy)
    raw_eporner = _fetch_eporner_latest(config, proxy)

    all_raw = raw_fapix + raw_ptx + raw_eporner

    dedup_seen: set[str] = set()
    final_items: list[dict[str, Any]] = []
    blocked_old_count = 0

    for item in all_raw:
        title = item["title"]
        dur_sec = item["duration_sec"]

        # 硬过滤 1：剔除低于 12 分钟短残片 / 预告片
        if dur_sec < min_dur:
            continue

        # 硬过滤 2：反老片重发假最新（如 2016/2022 老片在 2027 重新上传）
        if is_old_reupload(title, min_valid_year=2026):
            blocked_old_count += 1
            continue

        # 硬过滤 3：严禁预告/剪辑/重口/粗糙杂片
        check_blob = f"{title} {item.get('keywords', '')}"
        if contains_any_keyword(check_blob, block_keywords):
            continue

        if item["source"] == "Eporner" and 0 < item.get("rate", 0) < 3.5:
            continue

        actor_blob = f"{title} {' '.join(item.get('actors', []))} {item.get('keywords', '')}"
        matched_watch = match_actress_list(actor_blob, watchlist)
        matched_creators = match_actress_list(actor_blob, creator_entries)
        matched_studio = _match_studio(f"{title} {item.get('studio_hint', '')} {item.get('keywords', '')}", studios)
        if not matched_studio and item.get("studio_hint"):
            matched_studio = item["studio_hint"]

        is_watchlist = len(matched_watch) > 0
        is_curated = bool(matched_studio or matched_creators)

        # Fapix 原生 /videos/latest 与 /hq-porn/latest 全部保留（已过 12 分钟+黑名单+反老片过滤），确保严格按网站最新更新排且片量充足
        is_fapix_latest = item["source"] == "Fapix"
        if not is_watchlist and not is_curated and not is_fapix_latest:
            continue

        if item["source"] == "Eporner" and not is_watchlist and not matched_creators:
            if matched_studio == "Vixen" and "vixen vogel" in title.lower():
                continue

        display_actors: list[str] = []
        for a in matched_watch + matched_creators + item.get("actors", []):
            if a and a not in display_actors:
                display_actors.append(a)

        dedup_key = normalize_western_dedup_key(title, display_actors)
        if dedup_key in dedup_seen:
            continue
        dedup_seen.add(dedup_key)

        if is_watchlist:
            reason = "我的名单"
        elif matched_studio:
            reason = f"{matched_studio}"
        elif matched_creators:
            reason = "高颜个人向"
        else:
            reason = "Fapix 最新"

        final_items.append(
            {
                "id": make_item_id("west", item["url"]),
                "region": "west",
                "code": "",
                "title": title,
                "url": item["url"],
                "cover": item["cover"],
                "cover_fallback": item.get("cover_fallback", ""),
                "cover_cipher": "",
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
                "sort_rank": item.get("age_mins", item.get("rank", 500)),
            }
        )

    # 严格按日期新->旧，同日按真实发布时间/网站最新排序（不再把热门老片插到最前）
    final_items.sort(key=lambda x: (x["date"], x["published_at"], -x["sort_rank"]), reverse=True)
    print(
        f"[Western] 反老片引擎拦截 {blocked_old_count} 部翻新老片；最终保留 {len(final_items)} 部真新片"
        f"（Fapix {sum(1 for x in final_items if x['source']=='Fapix')} / "
        f"PornTrex {sum(1 for x in final_items if x['source']=='PornTrex')} / "
        f"Eporner {sum(1 for x in final_items if x['source']=='Eporner')} / "
        f"名单命中 {sum(1 for x in final_items if x['is_watchlist'])}）"
    )
    return final_items
