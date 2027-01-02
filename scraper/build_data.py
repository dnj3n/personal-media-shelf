"""主构建管线：拉取 Gist 动态名单 -> 抓取 Jable 与欧美站 -> 合并近30天历史 -> AES加密生成 docs/data.enc。"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

# 允许直接作为脚本运行
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scraper.common import detect_proxy, iso_now, today_str, TZ_SHANGHAI
from scraper.jable import scrape_jable
from scraper.western import scrape_western
from scraper.chinese import scrape_chinese
from scraper.onlyfans_weimi import scrape_onlyfans_weimi
from scraper.sync_gist import fetch_gist_state, merge_config_with_user_state

DEFAULT_CONFIG_PATH = ROOT / "config" / "watchlist.default.json"
DOCS_DATA_ENC = ROOT / "docs" / "data.enc"
CACHE_DIR = ROOT / ".cache"
ENCRYPT_SCRIPT = ROOT / "tools" / "encrypt.mjs"


def load_previous_items(password: str) -> dict[str, list[dict[str, Any]]]:
    """若仓库已存在加密的 docs/data.enc，先用密码解密恢复近 30 天历史记录，全程无需明文入库。"""
    if not DOCS_DATA_ENC.exists() or not password:
        return {"jp": [], "west": [], "cn": [], "of": []}
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".json") as tf:
            tmp_path = Path(tf.name)
        res = subprocess.run(
            ["node", str(ENCRYPT_SCRIPT), "decrypt", str(DOCS_DATA_ENC), str(tmp_path), password],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            print("[Build] 现有 data.enc 解密跳过（可能是首次更换密码），从零构建。")
            return {"jp": [], "west": [], "cn": [], "of": []}
        old_data = json.loads(tmp_path.read_text(encoding="utf-8"))
        return {
            "jp": old_data.get("jp", []),
            "west": old_data.get("west", []),
            "cn": old_data.get("cn", []),
            "of": old_data.get("of", []),
        }
    except Exception as exc:
        print(f"[Build] 读取历史数据失败（忽略）: {exc}")
        return {"jp": [], "west": [], "cn": [], "of": []}
    finally:
        if tmp_path and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def merge_and_prune(
    new_items: list[dict[str, Any]],
    old_items: list[dict[str, Any]],
    retention_days: int = 30,
    max_items: int = 600,
) -> list[dict[str, Any]]:
    """合并新旧数据：保留旧片首次出现的日期（让“当天更新”真实准确），同时刷新观看数/名单状态并按日期倒序。"""
    cutoff = (datetime.now(TZ_SHANGHAI) - timedelta(days=retention_days)).strftime("%Y-%m-%d")

    old_map: dict[str, dict[str, Any]] = {}
    for item in old_items:
        key = item.get("url") or item.get("id")
        if key:
            old_map[key] = item

    merged_map: dict[str, dict[str, Any]] = {}

    # 1. 先放入本次抓到的新条目：如果之前已存在，保留其最早发现的 date，防止每天重复把旧片顶成“今天”
    for item in new_items:
        key = item.get("url") or item.get("id")
        if not key:
            continue
        prev = old_map.get(key)
        if prev:
            # 保留早先日期（对于 Fapix/Jable 这种没给精确发布日的站尤其关键）
            if prev.get("date") and prev["date"] < item["date"]:
                item["date"] = prev["date"]
                item["published_at"] = prev.get("published_at", item["published_at"])
        merged_map[key] = item

    # 2. 补充之前抓到但本次掉出前几页的历史条目（在 retention_days 期内）
    for key, prev in old_map.items():
        if key in merged_map:
            continue
        if (prev.get("date") or "1970-01-01") >= cutoff:
            merged_map[key] = prev

    result = list(merged_map.values())
    # 严格按“当天更新往后排”：日期新->旧，同日按抓取/发布时间新->旧，同批次按原始页面顺序
    result.sort(
        key=lambda x: (
            x.get("date", ""),
            x.get("published_at", ""),
            -int(x.get("sort_rank", 999)),
        ),
        reverse=True,
    )
    return result[:max_items]


def run_build(
    password: str,
    proxy: str | None = None,
    jable_pages: int = 8,
    skip_jp: bool = False,
    skip_west: bool = False,
    skip_cn: bool = False,
    skip_of: bool = False,
    save_dev_plain: bool = False,
) -> dict[str, Any]:
    base_cfg = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))

    gist_id = os.environ.get("SYNC_GIST_ID", "").strip()
    gist_token = os.environ.get("SYNC_GIST_TOKEN", "").strip()
    user_state = fetch_gist_state(gist_id, gist_token, proxy=proxy)
    cfg = merge_config_with_user_state(base_cfg, user_state)

    if proxy:
        print(f"[Build] 使用代理: {proxy}")
    else:
        print("[Build] 直连模式（未检测到代理或处于云端环境）")

    old_data = load_previous_items(password)

    jp_new: list[dict[str, Any]] = []
    west_new: list[dict[str, Any]] = []
    cn_new: list[dict[str, Any]] = []
    of_new: list[dict[str, Any]] = []

    if not skip_jp:
        try:
            jp_new = scrape_jable(cfg, proxy=proxy, max_pages=jable_pages)
        except Exception as exc:
            print(f"[Build] 日本区抓取异常（保留历史数据）: {exc}")

    if not skip_west:
        try:
            west_new = scrape_western(cfg, proxy=proxy)
        except Exception as exc:
            print(f"[Build] 欧美区抓取异常（保留历史数据）: {exc}")

    if not skip_cn:
        try:
            cn_new = scrape_chinese(cfg, proxy=proxy)
        except Exception as exc:
            print(f"[Build] 国产区抓取异常（保留历史数据）: {exc}")

    if not skip_of:
        try:
            of_new = scrape_onlyfans_weimi(cfg, proxy=proxy)
        except Exception as exc:
            print(f"[Build] OF·微密区抓取异常（保留历史数据）: {exc}")

    retention_days = int(cfg.get("retention_days", 30))
    jp_final = merge_and_prune(jp_new, old_data["jp"], retention_days=retention_days)
    west_final = merge_and_prune(west_new, old_data["west"], retention_days=retention_days)
    cn_final = merge_and_prune(cn_new, old_data["cn"], retention_days=retention_days)
    of_final = merge_and_prune(of_new, old_data["of"], retention_days=retention_days)

    payload = {
        "updated_at": iso_now(),
        "today": today_str(),
        "stats": {
            "jp_total": len(jp_final),
            "jp_watchlist": sum(1 for x in jp_final if x.get("is_watchlist")),
            "west_total": len(west_final),
            "west_watchlist": sum(1 for x in west_final if x.get("is_watchlist")),
            "cn_total": len(cn_final),
            "cn_watchlist": sum(1 for x in cn_final if x.get("is_watchlist")),
            "of_total": len(of_final),
            "of_watchlist": sum(1 for x in of_final if x.get("is_watchlist")),
        },
        "defaults": {
            "jp_actresses": [x["name"] for x in base_cfg.get("jp_actresses", [])],
            "west_watchlist": [x["name"] for x in base_cfg.get("west_watchlist", [])],
            "west_studios": [x["name"] for x in base_cfg.get("west_curated_studios", [])],
            "cn_watchlist": [x["name"] for x in base_cfg.get("cn_watchlist", [])],
            "of_watchlist": [x["name"] for x in base_cfg.get("of_watchlist", [])],
        },
        "jp": jp_final,
        "west": west_final,
        "cn": cn_final,
        "of": of_final,
    }

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    plain_tmp = CACHE_DIR / "data.dev.json"
    plain_tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    if password:
        subprocess.run(
            ["node", str(ENCRYPT_SCRIPT), "encrypt", str(plain_tmp), str(DOCS_DATA_ENC), password],
            check=True,
        )
        if not save_dev_plain:
            plain_tmp.unlink(missing_ok=True)
    else:
        print("[Build] 警告：未提供密码，仅输出明文到 .cache/data.dev.json，未生成 docs/data.enc")

    print(
        f"[Build] 完成！日本 {payload['stats']['jp_total']} 部（名单 {payload['stats']['jp_watchlist']}），"
        f"欧美 {payload['stats']['west_total']} 部（名单 {payload['stats']['west_watchlist']}），"
        f"国产 {payload['stats']['cn_total']} 部（关注 {payload['stats']['cn_watchlist']}），"
        f"OF·微密 {payload['stats']['of_total']} 部（关注 {payload['stats']['of_watchlist']}）。"
    )
    return payload


def main():
    parser = argparse.ArgumentParser(description="Media Radar 数据抓取与加密构建")
    parser.add_argument("--password", default=os.environ.get("MEDIA_RADAR_PASSWORD", ""), help="前端访问密码（用于 AES 加密）")
    parser.add_argument("--proxy", default="", help="手动指定代理，如 http://127.0.0.1:7897；留空则自动探测")
    parser.add_argument("--jable-pages", type=int, default=8, help="抓取 Jable 最近更新页数")
    parser.add_argument("--skip-jp", action="store_true")
    parser.add_argument("--skip-west", action="store_true")
    parser.add_argument("--skip-cn", action="store_true")
    parser.add_argument("--skip-of", action="store_true")
    parser.add_argument("--keep-dev", action="store_true", help="保留 .cache/data.dev.json 供本地检查")
    args = parser.parse_args()

    proxy = args.proxy.strip() or detect_proxy()
    run_build(
        password=args.password.strip(),
        proxy=proxy,
        jable_pages=args.jable_pages,
        skip_jp=args.skip_jp,
        skip_west=args.skip_west,
        skip_cn=args.skip_cn,
        skip_of=args.skip_of,
        save_dev_plain=args.keep_dev,
    )


if __name__ == "__main__":
    main()
