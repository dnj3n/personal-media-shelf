"""日本片抓取器：锁定 jable.tv 最近更新，支持名单女优匹配与大厂高赞精品筛选。"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from typing import Any
from lxml import html
from playwright.sync_api import sync_playwright

from .common import (
    contains_any_keyword,
    extract_jav_code,
    format_duration,
    iso_now,
    make_item_id,
    match_actress_list,
    match_studio_prefix,
    parse_duration_sec,
    parse_views_count,
    today_str,
)


def _launch_persistent(p, proxy: str | None):
    """使用非无痕持久化上下文（launch_persistent_context），2 秒即可稳定通过 Jable Cloudflare 检查。"""
    is_ci = os.environ.get("GITHUB_ACTIONS", "").lower() == "true"
    base_args = ["--disable-blink-features=AutomationControlled"]
    if is_ci:
        base_args.extend(["--no-sandbox", "--disable-dev-shm-usage"])
    else:
        base_args.extend(["--window-position=-2400,-2400", "--window-size=1280,800"])

    candidates = []
    if not is_ci:
        candidates.append({"channel": "chrome", "headless": False})
        candidates.append({"channel": "msedge", "headless": False})
    candidates.append({"headless": False})
    candidates.append({"headless": True})

    last_err = None
    for cand in candidates:
        user_data_dir = tempfile.mkdtemp(prefix="jable_profile_")
        try:
            kwargs: dict[str, Any] = {
                "args": base_args,
                "viewport": {"width": 1280, "height": 800},
                **cand,
            }
            if proxy:
                kwargs["proxy"] = {"server": proxy}
            ctx = p.chromium.launch_persistent_context(user_data_dir, **kwargs)
            return ctx, user_data_dir
        except Exception as exc:
            shutil.rmtree(user_data_dir, ignore_errors=True)
            last_err = exc
    raise RuntimeError(f"无法启动 Playwright 浏览器: {last_err}")


def _wait_cloudflare(page, max_wait_sec: int = 20) -> str:
    for _ in range(max_wait_sec // 2):
        page.wait_for_timeout(2000)
        title = page.title()
        content = page.content()
        if (
            "Just a moment" not in title
            and "請稍候" not in title
            and "请稍候" not in title
            and "Attention Required" not in title
            and "video-img-box" in content
        ):
            return content
    return page.content()


def _parse_jable_page(content: str) -> list[dict[str, Any]]:
    doc = html.fromstring(content)
    boxes = doc.xpath("//div[contains(@class,'video-img-box')]")
    results: list[dict[str, Any]] = []
    for box in boxes:
        link_el = box.xpath(".//div[contains(@class,'img-box')]//a[@href]")
        if not link_el:
            continue
        url = link_el[0].get("href", "").strip()
        if "/videos/" not in url:
            continue

        img_el = box.xpath(".//div[contains(@class,'img-box')]//img")
        cover_small = ""
        cover_hd = ""
        preview_video = ""
        if img_el:
            cover_small = (img_el[0].get("data-src") or img_el[0].get("src") or "").strip()
            preview_video = (img_el[0].get("data-preview") or "").strip()
            if cover_small:
                # 将 320x180 缩略图升级为同目录高清原封面 preview.jpg（清晰度提升 ~3.4x）
                cover_hd = re.sub(r"/\d+x\d+/\d+\.jpg$", "/preview.jpg", cover_small)
        dur_text = box.xpath("string(.//div[contains(@class,'absolute-bottom-right')]//span)").strip()
        duration_sec = parse_duration_sec(dur_text)

        title = box.xpath("string(.//h6[contains(@class,'title')]//a)").strip()
        if not title:
            continue

        sub_el = box.xpath(".//p[contains(@class,'sub-title')]")
        views = 0
        likes = 0
        if sub_el:
            raw_nums = re.findall(r"\d[\d\s,]*", " ".join(sub_el[0].itertext()))
            cleaned = [parse_views_count(x) for x in raw_nums if x.strip()]
            if len(cleaned) >= 1:
                views = cleaned[0]
            if len(cleaned) >= 2:
                likes = cleaned[1]

        code = extract_jav_code(f"{title} {url}")
        results.append(
            {
                "url": url,
                "cover": cover_hd or cover_small,
                "cover_fallback": cover_small,
                "preview_video": preview_video,
                "title": title,
                "code": code,
                "duration_sec": duration_sec,
                "duration": format_duration(duration_sec) or dur_text,
                "views": views,
                "likes": likes,
            }
        )
    return results


def scrape_jable(config: dict[str, Any], proxy: str | None = None, max_pages: int = 5) -> list[dict[str, Any]]:
    """抓取 Jable 最近更新前 max_pages 页，匹配名单女优与大厂高质精选。"""
    watchlist = config.get("jp_actresses", [])
    curated_prefixes = config.get("jp_curated_prefixes", {})
    curated_actresses = config.get("jp_curated_actresses", [])
    block_keywords = config.get("jp_block_keywords", [])

    raw_items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    with sync_playwright() as p:
        ctx, profile_dir = _launch_persistent(p, proxy)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()

            for page_num in range(1, max_pages + 1):
                url = (
                    "https://jable.tv/latest-updates/"
                    if page_num == 1
                    else f"https://jable.tv/latest-updates/{page_num}/"
                )
                try:
                    if page_num > 1:
                        page.wait_for_timeout(1800)
                    page.goto(url, wait_until="domcontentloaded", timeout=30000)
                    content = _wait_cloudflare(page, max_wait_sec=24 if page_num == 1 else 18)
                    parsed = _parse_jable_page(content)
                    print(f"[Jable] 第 {page_num} 页抓到 {len(parsed)} 部 (title={page.title()[:40]!r})")
                    if not parsed:
                        break
                    for idx, item in enumerate(parsed):
                        if item["url"] in seen_urls:
                            continue
                        seen_urls.add(item["url"])
                        item["page_rank"] = (page_num - 1) * 100 + idx
                        raw_items.append(item)
                except Exception as exc:
                    print(f"[Jable] 第 {page_num} 页失败: {exc}")
                    if page_num == 1:
                        break
        finally:
            ctx.close()
            shutil.rmtree(profile_dir, ignore_errors=True)

    today = today_str()
    scraped_at = iso_now()
    final_items: list[dict[str, Any]] = []

    for item in raw_items:
        title = item["title"]
        code = item["code"]
        dur_sec = item["duration_sec"]

        # 过滤太短的片段（Jable 正片通常 >= 30 分钟，保底 20 分钟）
        if 0 < dur_sec < 1200:
            continue

        # 1) 检查是否命中用户的收藏女优名单
        matched_watchlist = match_actress_list(title, watchlist)

        # 2) 非名单女优，走大厂 / 高颜值扩展池 / 高赞精选过滤，并应用黑名单
        is_watchlist = len(matched_watchlist) > 0
        if not is_watchlist and contains_any_keyword(title, block_keywords):
            continue

        studio = match_studio_prefix(code, curated_prefixes)
        matched_curated_actress = [a for a in curated_actresses if a.lower() in title.lower()]

        # 过滤 FC2 乱码无名素人（除非特别高赞且不命中黑名单）
        is_fc2 = code.startswith("FC2")
        if is_fc2 and not is_watchlist:
            continue

        # 判定是否入选精选池：命中名单女优 OR 命中指定大厂 OR 命中同审美高颜扩展女优 OR Jable高赞新作
        is_high_quality_pick = bool(studio or matched_curated_actress or item["likes"] >= 60)
        if not is_watchlist and not is_high_quality_pick:
            continue

        # 尝试从标题尾部提取女优名（Jable 标题末尾通常附带女优名）
        detected_actors = list(matched_watchlist)
        for ca in matched_curated_actress:
            if ca not in detected_actors:
                detected_actors.append(ca)
        if not detected_actors:
            # 从标题最后一个空格后猜测女优名（仅当是短中文/日文人名时）
            tail = title.strip().split(" ")[-1].strip()
            if 2 <= len(tail) <= 8 and not re.search(r"[0-9!！?？。，,]", tail) and tail != code:
                detected_actors.append(tail)

        reason = "我的名单" if is_watchlist else (f"{studio} 精选" if studio else ("同风格精选" if matched_curated_actress else "Jable 热门新片"))

        final_items.append(
            {
                "id": make_item_id("jp", code or item["url"]),
                "region": "jp",
                "code": code,
                "title": title,
                "url": item["url"],
                "cover": item["cover"],
                "cover_fallback": item.get("cover_fallback", ""),
                "preview_video": item.get("preview_video", ""),
                "preview_frames": [],
                "source": "Jable",
                "studio": studio,
                "actors": detected_actors,
                "is_watchlist": is_watchlist,
                "reason": reason,
                "quality": "HD",
                "duration": item["duration"],
                "duration_sec": dur_sec,
                "views": item["views"],
                "likes": item["likes"],
                "date": today,
                "published_at": scraped_at,
                "sort_rank": item["page_rank"],
            }
        )

    print(f"[Jable] 过滤后保留 {len(final_items)} 部（其中名单女优 {sum(1 for x in final_items if x['is_watchlist'])} 部）")
    return final_items
