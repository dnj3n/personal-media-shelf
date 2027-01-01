"""通用工具：代理检测、时长解析、画质与黑名单硬过滤、标题归一化。"""

from __future__ import annotations

import hashlib
import os
import re
import socket
from datetime import datetime, timezone, timedelta
from typing import Any

TZ_SHANGHAI = timezone(timedelta(hours=8))


def now_shanghai() -> datetime:
    return datetime.now(TZ_SHANGHAI)


def today_str() -> str:
    return now_shanghai().strftime("%Y-%m-%d")


def iso_now() -> str:
    return now_shanghai().isoformat(timespec="seconds")


def detect_proxy() -> str | None:
    """自动识别环境变量代理或本机常用梯子端口（GitHub Actions 下返回 None 直连）。"""
    if os.environ.get("GITHUB_ACTIONS", "").lower() == "true":
        return None
    for env_key in ("MEDIA_RADAR_PROXY", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        val = os.environ.get(env_key, "").strip()
        if val:
            return val
    for port in (7897, 7895, 7892, 7890, 10808, 10809):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                return f"http://127.0.0.1:{port}"
        except OSError:
            continue
    return None


def parse_duration_sec(text: str | int | float | None) -> int:
    """将 '1:23:45' / '24:15' / '45m' / 整数秒 统一解析为秒数。"""
    if text is None:
        return 0
    if isinstance(text, (int, float)):
        return int(text)
    s = str(text).strip()
    if not s:
        return 0
    if s.isdigit():
        return int(s)
    m = re.match(r"^(?:(\d+):)?(\d+):(\d+)$", s)
    if m:
        h = int(m.group(1) or 0)
        mi = int(m.group(2))
        sec = int(m.group(3))
        return h * 3600 + mi * 60 + sec
    m2 = re.search(r"(\d+)\s*(?:min|m)\b", s, re.I)
    if m2:
        return int(m2.group(1)) * 60
    return 0


def format_duration(sec: int) -> str:
    if sec <= 0:
        return ""
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def parse_views_count(text: str | int | None) -> int:
    if text is None:
        return 0
    if isinstance(text, int):
        return text
    s = str(text).strip().upper().replace(" ", "").replace(",", "")
    if not s:
        return 0
    mult = 1
    if s.endswith("M"):
        mult = 1_000_000
        s = s[:-1]
    elif s.endswith("K"):
        mult = 1_000
        s = s[:-1]
    try:
        return int(float(s) * mult)
    except ValueError:
        return 0


def normalize_text(s: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff\u3040-\u30ff]+", " ", s.lower()).strip()


def make_item_id(region: str, key: str) -> str:
    digest = hashlib.sha1(f"{region}:{key}".encode("utf-8")).hexdigest()[:12]
    return f"{region}_{digest}"


def extract_jav_code(text: str) -> str:
    """从 Jable 标题或链接提取标准番号（如 MIDA-901, SONE-520, FC2-PPV-1234567）。"""
    m = re.search(r"\b(FC2-PPV-\d{5,8}|[A-Z]{2,6}-\d{2,5})\b", text.upper())
    if m:
        return m.group(1)
    m2 = re.search(r"/videos/([a-z0-9]+-\d+)/?", text.lower())
    if m2:
        return m2.group(1).upper()
    return ""


def contains_any_keyword(text: str, keywords: list[str]) -> bool:
    low = text.lower()
    for kw in keywords:
        k = kw.strip().lower()
        if not k:
            continue
        if re.fullmatch(r"[a-z0-9 ]+", k):
            if re.search(rf"(?<![a-z0-9]){re.escape(k)}(?![a-z0-9])", low):
                return True
        else:
            if k in low:
                return True
    return False


def match_actress_list(text: str, entries: list[dict[str, Any]]) -> list[str]:
    """按别名表精准匹配名单女优/欧美博主。短纯英文名做词边界匹配，避免误伤。"""
    matched: list[str] = []
    low = text.lower()
    for entry in entries:
        canonical = entry["name"]
        aliases = entry.get("aliases") or [canonical]
        hit = False
        for alias in aliases:
            a = alias.strip()
            if not a:
                continue
            al = a.lower()
            if re.fullmatch(r"[a-z0-9 ._-]+", al):
                # 英文名使用词边界匹配（比如 AIKA 不会误匹配 MAIKA）
                if re.search(rf"(?<![a-z0-9]){re.escape(al)}(?![a-z0-9])", low):
                    hit = True
                    break
            else:
                if al in low:
                    hit = True
                    break
        if hit and canonical not in matched:
            matched.append(canonical)
    return matched


def match_studio_prefix(code: str, prefix_map: dict[str, list[str]]) -> str:
    if not code or "-" not in code:
        return ""
    prefix = code.split("-", 1)[0].upper()
    for studio, prefixes in prefix_map.items():
        if prefix in [p.upper() for p in prefixes]:
            return studio
    return ""


def normalize_western_dedup_key(title: str, actors: list[str]) -> str:
    """跨站去重键：去除站点后缀、画质词和符号，保留核心标题前 6 个有效词。"""
    clean = title.lower()
    clean = re.sub(r"\b(1080p|2160p|4k|uhd|hd|full|video|mp4|xxx|60fps|upscaled|free|porn)\b", " ", clean)
    words = re.findall(r"[a-z0-9]+", clean)
    core = " ".join(words[:7])
    if len(core) < 12 and actors:
        core = f"{actors[0].lower()} {core}".strip()
    return core
