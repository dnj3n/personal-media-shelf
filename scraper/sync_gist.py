"""与 GitHub Secret Gist 同步用户的动态名单（手机/电脑网页端修改后，云端爬虫自动读取）。"""

from __future__ import annotations

import json
from typing import Any
import requests

GIST_FILENAME = "media_radar_state.json"


def default_user_state() -> dict[str, Any]:
    return {
        "version": 1,
        "watched": [],
        "hidden": [],
        "custom_jp_add": [],
        "custom_jp_remove": [],
        "custom_west_add": [],
        "custom_west_remove": [],
        "custom_cn_add": [],
        "custom_cn_remove": [],
        "custom_of_add": [],
        "custom_of_remove": [],
        "updated_at": "",
    }


def fetch_gist_state(gist_id: str, token: str, proxy: str | None = None) -> dict[str, Any] | None:
    if not gist_id or not token:
        return None
    proxies = {"http": proxy, "https": proxy} if proxy else None
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
    }
    try:
        r = requests.get(f"https://api.github.com/gists/{gist_id}", headers=headers, proxies=proxies, timeout=15)
        if r.status_code != 200:
            print(f"[Gist] 读取失败 HTTP {r.status_code}")
            return None
        files = r.json().get("files", {})
        entry = files.get(GIST_FILENAME)
        if not entry or not entry.get("content"):
            return default_user_state()
        return json.loads(entry["content"])
    except Exception as exc:
        print(f"[Gist] 读取异常（使用默认名单继续）: {exc}")
        return None


def merge_config_with_user_state(base_config: dict[str, Any], state: dict[str, Any] | None) -> dict[str, Any]:
    """将手机/电脑网页端新增或移除的女优/欧美博主合并进本次抓取配置。"""
    cfg = json.loads(json.dumps(base_config))
    if not state:
        return cfg

    # 日本女优增删
    jp_removed = {x.strip().lower() for x in state.get("custom_jp_remove", []) if x.strip()}
    jp_list = [x for x in cfg.get("jp_actresses", []) if x["name"].strip().lower() not in jp_removed]
    existing_jp = {x["name"].strip().lower() for x in jp_list}
    for name in state.get("custom_jp_add", []):
        clean = name.strip()
        if clean and clean.lower() not in existing_jp:
            jp_list.append({"name": clean, "aliases": [clean]})
            existing_jp.add(clean.lower())
    cfg["jp_actresses"] = jp_list

    # 欧美演员/博主增删
    west_removed = {x.strip().lower() for x in state.get("custom_west_remove", []) if x.strip()}
    west_list = [x for x in cfg.get("west_watchlist", []) if x["name"].strip().lower() not in west_removed]
    existing_west = {x["name"].strip().lower() for x in west_list}
    for name in state.get("custom_west_add", []):
        clean = name.strip()
        if clean and clean.lower() not in existing_west:
            west_list.append({"name": clean, "aliases": [clean.lower()]})
            existing_west.add(clean.lower())
    cfg["west_watchlist"] = west_list

    # 国产博主/关键词增删
    cn_removed = {x.strip().lower() for x in state.get("custom_cn_remove", []) if x.strip()}
    cn_list = [x for x in cfg.get("cn_watchlist", []) if x["name"].strip().lower() not in cn_removed]
    existing_cn = {x["name"].strip().lower() for x in cn_list}
    for name in state.get("custom_cn_add", []):
        clean = name.strip()
        if clean and clean.lower() not in existing_cn:
            cn_list.append({"name": clean, "aliases": [clean.lower()]})
            existing_cn.add(clean.lower())
    cfg["cn_watchlist"] = cn_list

    # OF·微密 博主增删
    of_removed = {x.strip().lower() for x in state.get("custom_of_remove", []) if x.strip()}
    of_list = [x for x in cfg.get("of_watchlist", []) if x["name"].strip().lower() not in of_removed]
    existing_of = {x["name"].strip().lower() for x in of_list}
    for name in state.get("custom_of_add", []):
        clean = name.strip()
        if clean and clean.lower() not in existing_of:
            of_list.append({"name": clean, "aliases": [clean.lower()]})
            existing_of.add(clean.lower())
    cfg["of_watchlist"] = of_list
    return cfg
