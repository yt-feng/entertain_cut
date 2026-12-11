#!/usr/bin/env python3
"""Discover and download fresh, high-engagement entertainment videos via TikHub."""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit

import httpx


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_api import request_deepseek_json


VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".mkv", ".webm"}
AUDIO_EXTENSIONS = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".wma", ".aiff"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".avif"}
MEDIA_VALIDATION_TIMEOUT_SECONDS = 20
TIKHUB_VIDEO_SEARCH_URL = "https://api.tikhub.io/api/v1/douyin/search/fetch_video_search_v2"
TIKHUB_VIDEO_SEARCH_ENDPOINTS = (
    ("video_v2", TIKHUB_VIDEO_SEARCH_URL),
    ("video_v1", "https://api.tikhub.io/api/v1/douyin/search/fetch_video_search_v1"),
    ("general_v1", "https://api.tikhub.io/api/v1/douyin/search/fetch_general_search_v1"),
)
TIKHUB_KUAISHOU_SEARCH_URL = "https://api.tikhub.io/api/v1/kuaishou/app/search_comprehensive"
TIKHUB_BILIBILI_SEARCH_URL = "https://api.tikhub.io/api/v1/bilibili/web/fetch_general_search"
BILIBILI_PUBLIC_VIEW_URL = "https://api.bilibili.com/x/web-interface/view"
TIKHUB_SEARCH_UNIT_PRICE_USD = 0.01
TAVILY_SEARCH_URL = "https://api.tavily.com/search"
TAVILY_ENTERTAINMENT_DOMAINS = ["weibo.com", "sina.com.cn", "qq.com", "163.com", "sohu.com"]
HOT_CONTEXT_RELEVANCE_TERMS = [
    "娱乐",
    "明星",
    "内娱",
    "艺人",
    "演员",
    "歌手",
    "偶像",
    "综艺",
    "电视剧",
    "电影",
    "剧集",
    "新剧",
    "热播剧",
    "演唱会",
    "红毯",
    "官宣",
    "工作室",
]
HOT_CONTEXT_NEGATIVE_TITLE_TERMS = [
    "世界杯",
    "足球",
    "篮球",
    "球员",
    "球队",
    "总统",
    "国务卿",
    "选举",
    "股市",
    "财经",
]
HOT_CONTEXT_STATIC_TITLE_TERMS = [
    "明星专题",
    "电视专题",
    "实时滚动快讯",
    "聚合所有",
]
GENERIC_HOT_TERMS = {
    "上热门",
    "我要上热门",
    "抖音小助手",
    "抖音来客官方助推官",
    "DOU+上热门",
    "DOU+小助手",
    "娱乐",
    "明星",
    "综艺",
    "电视剧",
    "电影",
}
RETRYABLE_TIKHUB_STATUS_CODES = {408, 409, 425, 429, 500, 502, 503, 504}
FATAL_TIKHUB_STATUS_CODES = {401, 402, 403}
PROCESSED_MANIFEST = ROOT / "outputs" / "kc_entertain" / "processed_aweme_ids.json"

HOT_CONTEXT_QUERIES = [
    "内娱 明星 热搜 综艺 新剧",
    "热播剧 演员 综艺 明星 娱乐圈",
    "电影 上映 主演 明星 热议",
]
COMMENTABLE_TERMS = [
    "评论区",
    "网友",
    "热议",
    "争议",
    "吐槽",
    "吵翻",
    "开撕",
    "对比",
    "同框",
    "路人",
    "粉丝",
    "演技",
    "妆造",
    "番位",
    "CP",
    "反差",
    "破防",
    "泪目",
    "笑死",
    "翻车",
    "封神",
    "出圈",
    "名场面",
    "没想到",
]
LOW_SIGNAL_TERMS = [
    "壁纸",
    "卡点",
    "混剪",
    "剪辑教程",
    "调色教程",
    "素材",
    "库存",
    "随拍",
    "饭拍直拍",
    "无水印",
    "搬运",
]
EXPLAINER_TERMS = [
    "娱乐解说",
    "影视解说",
    "电影解说",
    "娱评",
    "锐评",
    "个人观点",
    "我来聊",
    "聊一聊",
    "盘点",
    "爆料",
    "吃瓜",
    "八卦",
    "内娱瓜",
    "揭秘",
    "reaction",
    "React",
]
STAR_CLIP_CUES = [
    "现场",
    "舞台",
    "采访",
    "访谈",
    "综艺",
    "花絮",
    "路透",
    "直播",
    "红毯",
    "演唱会",
    "首映礼",
    "片段",
    "cut",
    "CUT",
    "名场面",
    "剧集",
    "正片",
    "饭拍",
]
KNOWN_ENTITIES = [
    "王一博",
    "肖战",
    "杨紫",
    "赵丽颖",
    "迪丽热巴",
    "刘亦菲",
    "白鹿",
    "赵露思",
    "成毅",
    "檀健次",
    "张凌赫",
    "丁禹兮",
    "田曦薇",
    "虞书欣",
    "杨幂",
    "唐嫣",
    "刘诗诗",
    "胡歌",
    "邓为",
    "龚俊",
    "王鹤棣",
    "张晚意",
    "吴磊",
    "易烊千玺",
    "王俊凯",
    "王源",
    "范丞丞",
    "黄明昊",
    "周深",
    "薛之谦",
    "张艺兴",
    "沈腾",
    "马丽",
    "贾玲",
    "雷佳音",
    "于正",
    "郭敬明",
    "何炅",
    "谢娜",
    "杨迪",
    "宁静",
    "那英",
    "乘风",
    "浪姐",
    "披荆斩棘",
    "奔跑吧",
    "中餐厅",
    "王牌对王牌",
    "花儿与少年",
    "歌手",
    "五十公里桃花坞",
    "无限超越班",
]
NON_PERSON_ENTITIES = {
    "乘风",
    "浪姐",
    "披荆斩棘",
    "奔跑吧",
    "中餐厅",
    "王牌对王牌",
    "花儿与少年",
    "歌手",
    "五十公里桃花坞",
    "无限超越班",
}
CELEBRITY_ENTITIES = {entity for entity in KNOWN_ENTITIES if entity not in NON_PERSON_ENTITIES}


def main() -> int:
    args = parse_args()
    configured_max_search_requests = max(0, int(args.max_search_requests))
    try:
        budget_max_search_requests = search_request_limit_for_budget(args.daily_budget_usd)
        args.max_search_requests = resolve_search_request_limit(
            configured_max_search_requests,
            args.daily_budget_usd,
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    work_dir = project_path(args.work_dir)
    reports_dir = work_dir / "reports"
    if args.hot_context_only:
        reports_dir.mkdir(parents=True, exist_ok=True)
        hot_context = collect_hot_context(args, reports_dir)
        print(json.dumps(hot_context, ensure_ascii=False, indent=2), flush=True)
        return 0 if hot_context.get("terms") else 2

    api_key = os.environ.get("TIKHUB_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("TIKHUB_API_KEY is required for TikHub source discovery.")

    discovery_dir = work_dir / "discovery"
    selected_dir = work_dir / "selected"
    downloads_dir = work_dir / "downloads" / "tikhub"
    for path in (discovery_dir, selected_dir, reports_dir, downloads_dir):
        path.mkdir(parents=True, exist_ok=True)

    processed_manifest = project_path(args.processed_manifest)
    processed_ids = load_processed_ids(processed_manifest)
    hot_context = collect_hot_context(args, reports_dir)
    history = load_search_history(os.environ.get("KC_SEARCH_HISTORY_FILE"), args.output_date)
    prior_searches = history.get("prior_searches", {})
    discovery_topics = {"terms": dedupe_keep_order(hot_context["terms"] + history.get("prior_entities", []))}
    keywords = plan_search_keywords(args, split_terms(args.seed_keywords), discovery_topics, prior_searches.get("douyin"))
    run_info: dict[str, Any] = {
        "provider": "tikhub",
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "work_dir": str(work_dir),
        "keywords": keywords,
        "prior_searches": prior_searches,
        "preferred_douyin_endpoint": history.get("preferred_douyin_endpoint"),
        "hot_context": hot_context,
        "commands": [],
        "errors": [],
        "requested_limit": args.limit,
        "minimum_selected_videos": args.min_selected_videos,
        "max_search_requests": args.max_search_requests,
        "search_budget": {
            "configured_max_requests": configured_max_search_requests,
            "daily_budget_usd": args.daily_budget_usd,
            "unit_price_usd": TIKHUB_SEARCH_UNIT_PRICE_USD,
            "budget_max_requests": budget_max_search_requests,
            "effective_max_requests": args.max_search_requests,
            "douyin_search_requests": min(
                max(0, int(args.douyin_search_requests)),
                max(0, int(args.max_search_requests)),
            ),
        },
        "processed_manifest": str(processed_manifest),
        "processed_id_count": len(processed_ids),
        "quality_rules": {
            "recent_hours": args.recent_hours,
            "min_duration_seconds": args.min_duration_seconds,
            "target_min_duration_seconds": args.target_min_duration_seconds,
            "max_duration_seconds": args.max_duration_seconds,
            "primary_min_likes": args.primary_min_likes,
            "fallback_min_likes": args.fallback_min_likes,
            "emergency_min_likes": args.emergency_min_likes,
            "tikhub_filter_duration": resolve_duration_filter(args),
            "multiplatform_equivalent": {
                "primary": "10000 likes, or Bilibili 500000 plays and 1500 interactions",
                "fallback": "1000 likes, or Bilibili 100000 plays and 300 interactions",
            },
        },
    }

    candidates = fetch_candidates(args, api_key, keywords, discovery_dir, run_info)
    enrich_hot_context_from_candidates(hot_context, candidates)
    run_info["hot_context"] = hot_context
    write_json(reports_dir / "hot_context.json", hot_context)
    strong_before_fallback = select_candidates(
        candidates,
        download_target_count(args),
        args.recent_hours,
        args.primary_min_likes,
        args.fallback_min_likes,
        args.fallback_min_likes,
        args.min_duration_seconds,
        args.target_min_duration_seconds,
        args.max_duration_seconds,
        args.must_include_terms,
        args.exclude_terms,
        processed_ids,
        hot_context,
    )
    diverse_strong_before_fallback = diversify_candidates(
        strong_before_fallback,
        max_per_celebrity=max(1, int(args.max_videos_per_celebrity)),
    )
    diverse_primary_before_fallback = [
        item
        for item in diverse_strong_before_fallback
        if int_or_zero(item.get("engagement_tier_rank")) >= 3
    ]
    run_info["multiplatform_fallback"] = {
        "enabled": bool(args.multiplatform_fallback),
        "required_strong_candidates": download_target_count(args),
        "douyin_strong_candidates": len(strong_before_fallback),
        "douyin_diverse_strong_candidates": len(diverse_strong_before_fallback),
        "douyin_diverse_primary_candidates": len(diverse_primary_before_fallback),
        "triggered": False,
    }
    if (
        args.multiplatform_fallback
        and needs_multiplatform_fallback(
            diverse_strong_before_fallback,
            publish_limit=max(1, int(args.limit)),
            reserve_target=download_target_count(args),
        )
        and not run_info.get("tikhub_fatal_error")
    ):
        run_info["multiplatform_fallback"]["triggered"] = True
        candidates.extend(
            fetch_multiplatform_candidates(
                args,
                api_key,
                hot_context,
                discovery_dir,
                run_info,
                existing_candidates=candidates,
            )
        )
        enrich_hot_context_from_candidates(hot_context, candidates)
        run_info["hot_context"] = hot_context
        write_json(reports_dir / "hot_context.json", hot_context)
    used_search_requests = len(run_info.get("tikhub_attempts", []))
    run_info["search_budget"].update(
        {
            "used_requests": used_search_requests,
            "estimated_cost_usd": round(used_search_requests * TIKHUB_SEARCH_UNIT_PRICE_USD, 2),
        }
    )
    selected = select_candidates(
        candidates,
        max(args.limit, args.limit * max(1, args.download_candidate_multiplier)),
        args.recent_hours,
        args.primary_min_likes,
        args.fallback_min_likes,
        args.emergency_min_likes,
        args.min_duration_seconds,
        args.target_min_duration_seconds,
        args.max_duration_seconds,
        args.must_include_terms,
        args.exclude_terms,
        processed_ids,
        hot_context,
    )
    selected = deepseek_candidate_review(args, selected, hot_context, run_info)
    selected = diversify_candidates(
        selected,
        max_per_celebrity=max(1, int(args.max_videos_per_celebrity)),
        run_info=run_info,
    )
    write_reports(reports_dir, keywords, candidates, selected, run_info)

    if not selected:
        print("TikHub returned no selected candidates. Reports were still written.")
        return 0

    downloaded_ids = download_selected(args, selected, downloads_dir, selected_dir, run_info)
    successful_ids = downloaded_ids
    if successful_ids:
        selected = [
            item for item in selected if str(item.get("aweme_id") or "") in successful_ids
        ][: download_target_count(args)]
        rewrite_selected_dir(selected_dir, selected)
        run_info["processed_manifest_pending"] = {
            "path": str(processed_manifest),
            "candidate_count": len(selected),
            "reason": "committed by the wrapper after all selected KC outputs succeed",
        }
    record_selected_files(selected_dir, run_info)
    run_info["downloaded_ids"] = sorted(downloaded_ids)
    write_reports(reports_dir, keywords, candidates, selected, run_info)

    selected_file_count = count_selected_files(selected_dir)
    print(
        f"TikHub selected files: {selected_file_count}/{download_target_count(args)} "
        f"(publish target {args.limit}, minimum {args.min_selected_videos})",
        flush=True,
    )
    if selected_file_count < min(max(1, args.limit), max(1, args.min_selected_videos)):
        run_info["minimum_not_met"] = (
            f"Only {selected_file_count}/{args.limit} selected videos downloaded; "
            f"minimum for publishing is {args.min_selected_videos}."
        )
        write_reports(reports_dir, keywords, candidates, selected, run_info)
    print(f"Reports: {reports_dir}")
    print(f"Selected copies: {selected_dir}")
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", default=ROOT / "work" / "douyin_tikhub_daily")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--min-selected-videos", type=int, default=5)
    parser.add_argument("--recent-hours", type=int, default=720)
    parser.add_argument("--primary-min-likes", type=int, default=10_000)
    parser.add_argument("--fallback-min-likes", type=int, default=1_000)
    parser.add_argument("--emergency-min-likes", type=int, default=1_000)
    parser.add_argument("--min-duration-seconds", type=int, default=0)
    parser.add_argument("--target-min-duration-seconds", type=int, default=60)
    parser.add_argument("--max-duration-seconds", type=int, default=300)
    parser.add_argument("--download-candidate-multiplier", type=int, default=4)
    parser.add_argument("--max-search-requests", type=int, default=15)
    parser.add_argument("--douyin-search-requests", type=int, default=10)
    parser.add_argument(
        "--daily-budget-usd",
        type=float,
        default=0.15,
        help="Hard TikHub search budget; every endpoint attempt counts against it. Use 0 to disable the dollar cap.",
    )
    parser.add_argument("--pages-per-keyword", type=int, default=1)
    parser.add_argument("--tikhub-filter-duration", default="auto", help="TikHub filter_duration; auto, 0, 0-1, 1-5, or 5-10000.")
    parser.add_argument("--request-timeout-seconds", type=int, default=45)
    parser.add_argument("--search-retry-attempts", type=int, default=2)
    parser.add_argument("--download-timeout-seconds", type=int, default=120)
    parser.add_argument("--download-max-urls", type=int, default=3)
    parser.add_argument("--download-reserve-count", type=int, default=2)
    parser.add_argument("--yt-dlp-timeout-seconds", type=int, default=180)
    parser.add_argument("--multiplatform-fallback", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--max-videos-per-celebrity", type=int, default=2)
    parser.add_argument("--processed-manifest", default=str(PROCESSED_MANIFEST))
    parser.add_argument("--output-date", default="")
    parser.add_argument("--hot-context", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--hot-context-provider", choices=["auto", "tavily", "legacy"], default="auto")
    parser.add_argument("--hot-context-only", action="store_true")
    parser.add_argument("--hot-context-max-items", type=int, default=24)
    parser.add_argument("--deepseek-candidate-review", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--deepseek-candidate-review-count", type=int, default=30)
    parser.add_argument("--seed-keywords", default="")
    parser.add_argument("--must-include-terms", default="")
    parser.add_argument("--exclude-terms", default="")
    return parser.parse_args()


def search_request_limit_for_budget(daily_budget_usd: float) -> int | None:
    budget = float(daily_budget_usd)
    if not math.isfinite(budget) or budget < 0:
        raise ValueError("--daily-budget-usd must be a finite non-negative number.")
    if budget == 0:
        return None
    request_limit = math.floor((budget + 1e-9) / TIKHUB_SEARCH_UNIT_PRICE_USD)
    if request_limit < 1:
        raise ValueError(
            f"--daily-budget-usd must be at least ${TIKHUB_SEARCH_UNIT_PRICE_USD:.2f} "
            "or exactly 0 to disable the dollar cap."
        )
    return request_limit


def resolve_search_request_limit(configured_max: int, daily_budget_usd: float) -> int:
    configured_limit = max(0, int(configured_max))
    budget_limit = search_request_limit_for_budget(daily_budget_usd)
    if budget_limit is None:
        return configured_limit
    if configured_limit:
        return min(configured_limit, budget_limit)
    return budget_limit


def douyin_request_limit(args: argparse.Namespace) -> int:
    overall = max(0, int(args.max_search_requests))
    provider = max(0, int(getattr(args, "douyin_search_requests", overall)))
    return min(overall, provider) if overall and provider else overall or provider


def fetch_candidates(
    args: argparse.Namespace,
    api_key: str,
    keywords: list[str],
    discovery_dir: Path,
    run_info: dict[str, Any],
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()
    request_count = 0
    # Endpoint fallback/retries are paid attempts too. Reserve the remainder
    # for other platforms even when an individual Douyin keyword fails.
    max_search_requests = douyin_request_limit(args)
    preferred_endpoint = run_info.get("preferred_douyin_endpoint") or TIKHUB_VIDEO_SEARCH_ENDPOINTS[0][0]
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "kc-entertain-daily/1.0",
    }
    timeout = httpx.Timeout(connect=15, read=args.request_timeout_seconds, write=20, pool=15)
    with httpx.Client(headers=headers, timeout=timeout, follow_redirects=True) as client:
        for keyword in keywords:
            if max_search_requests and request_count >= max_search_requests:
                break
            cursor = 0
            search_id = ""
            backtrace = ""
            for page in range(max(1, args.pages_per_keyword)):
                if max_search_requests and request_count >= max_search_requests:
                    break
                payload = {
                    "keyword": keyword,
                    "cursor": cursor,
                    "sort_type": "1",
                    "publish_time": resolve_publish_time_filter(args.recent_hours),
                    "filter_duration": resolve_duration_filter(args),
                    "content_type": "1",
                    "search_id": search_id,
                    "backtrace": backtrace,
                }
                try:
                    result = request_tikhub_search(
                        client,
                        payload,
                        keyword=keyword,
                        page=page + 1,
                        preferred_endpoint=preferred_endpoint,
                        request_count=request_count,
                        max_search_requests=max_search_requests,
                        retry_attempts=max(1, int(args.search_retry_attempts)),
                        run_info=run_info,
                    )
                    request_count = int(result["request_count"])
                    data = result.get("data")
                    if not isinstance(data, dict):
                        message = str(result.get("error") or "TikHub search returned no usable response")
                        run_info["errors"].append(
                            f"TikHub search failed keyword={keyword!r} page={page + 1}: {message}"
                        )
                        if result.get("fatal"):
                            run_info["tikhub_fatal_error"] = message
                            return candidates
                        break
                    preferred_endpoint = str(result.get("endpoint") or preferred_endpoint)
                    write_json(discovery_dir / f"tikhub_{safe_slug(keyword)}_{page + 1}.json", data)
                    page_items = 0
                    for aweme in iter_aweme_infos(data):
                        item = normalize_aweme(aweme, keyword, discovery_dir)
                        aweme_id = str(item.get("aweme_id") or "")
                        key = aweme_id or str(item.get("url") or "")
                        if not key or key in seen:
                            continue
                        seen.add(key)
                        rejection = candidate_media_rejection_reason(item)
                        if rejection:
                            run_info.setdefault("media_candidate_rejections", []).append(
                                {"aweme_id": item.get("aweme_id"), "reason": rejection}
                            )
                            continue
                        candidates.append(item)
                        page_items += 1
                    run_info.setdefault("tikhub_search", []).append(
                        {
                            "keyword": keyword,
                            "page": page + 1,
                            "count": page_items,
                            "cursor": cursor,
                            "publish_time": payload["publish_time"],
                            "filter_duration": payload["filter_duration"],
                            "endpoint": preferred_endpoint,
                            "request_count": request_count,
                        }
                    )
                    next_cursor = find_first_value(data, {"cursor"})
                    next_search_id = find_first_value(data, {"search_id"})
                    next_backtrace = find_first_value(data, {"backtrace"})
                    if next_cursor is None or int_or_zero(next_cursor) == cursor:
                        break
                    cursor = int_or_zero(next_cursor)
                    search_id = str(next_search_id or search_id or "")
                    backtrace = str(next_backtrace or backtrace or "")
                except Exception as exc:  # noqa: BLE001
                    message = f"TikHub search failed keyword={keyword!r} page={page + 1}: {exc}"
                    run_info["errors"].append(message)
                    print(message, flush=True)
                    break
    return candidates


def fetch_multiplatform_candidates(
    args: argparse.Namespace,
    api_key: str,
    hot_context: dict[str, Any],
    discovery_dir: Path,
    run_info: dict[str, Any],
    *,
    existing_candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Use the remaining TikHub budget for metric-sorted Kuaishou and Bilibili search."""
    attempts_log = run_info.setdefault("tikhub_attempts", [])
    max_requests = max(0, int(args.max_search_requests))
    remaining = max_requests - len(attempts_log) if max_requests else 0
    fallback_info = run_info.setdefault("multiplatform_fallback", {})
    fallback_info["available_requests"] = max(0, remaining)
    fallback_info["searches"] = []
    if remaining <= 0:
        fallback_info["reason"] = "TikHub request budget exhausted by Douyin search"
        return []

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "kc-entertain-daily/1.0",
    }
    timeout = httpx.Timeout(connect=15, read=args.request_timeout_seconds, write=20, pool=15)
    discovered: list[dict[str, Any]] = []
    with httpx.Client(headers=headers, timeout=timeout, follow_redirects=True) as client:
        jobs = plan_multiplatform_searches(hot_context, run_info.get("prior_searches"), limit=remaining)
        for platform, keyword in jobs:
            if len(attempts_log) >= max_requests:
                break
            if platform == "kuaishou":
                endpoint = TIKHUB_KUAISHOU_SEARCH_URL
                params: dict[str, Any] = {
                    "keyword": keyword,
                    "sort_type": "most_likes",
                    "publish_time": "one_day",
                    "duration": "all",
                }
            else:
                endpoint = TIKHUB_BILIBILI_SEARCH_URL
                now_timestamp = int(dt.datetime.now(dt.timezone.utc).timestamp())
                params = {
                    "keyword": keyword,
                    "order": "click",
                    "page": 1,
                    "page_size": 30,
                    "duration": 1,
                    "pubtime_begin_s": max(0, now_timestamp - max(1, int(args.recent_hours)) * 3600),
                    "pubtime_end_s": now_timestamp,
                }

            attempt: dict[str, Any] = {
                "keyword": keyword,
                "page": 1,
                "platform": platform,
                "endpoint": f"{platform}_search",
                "request_number": len(attempts_log) + 1,
                "retry": 1,
            }
            try:
                response = client.get(endpoint, params=params)
                attempt["http_status"] = response.status_code
                response.raise_for_status()
                data = response.json()
                envelope_error = tikhub_envelope_error(data)
                if envelope_error:
                    raise ValueError(envelope_error)
            except (httpx.HTTPError, ValueError) as exc:
                attempt.update({"outcome": "error", "error": normalize_space(str(exc))[:1000]})
                attempts_log.append(attempt)
                run_info.setdefault("errors", []).append(
                    f"TikHub {platform} search failed keyword={keyword!r}: {exc}"
                )
                if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in FATAL_TIKHUB_STATUS_CODES:
                    run_info["tikhub_fatal_error"] = str(exc)
                    break
                continue

            attempts_log.append({**attempt, "outcome": "success"})
            raw_path = discovery_dir / f"tikhub_{platform}_{safe_slug(keyword)}.json"
            write_json(raw_path, data)
            items = normalize_platform_response(platform, data, keyword, raw_path)
            discovered.extend(items)
            fallback_info["searches"].append(
                {
                    "platform": platform,
                    "keyword": keyword,
                    "count": len(items),
                    "sort": "most_likes" if platform == "kuaishou" else "most_plays",
                    "publish_time": "one_day" if platform == "kuaishou" else "exact_server_window",
                }
            )

        enrich_bilibili_candidates(discovered, args.recent_hours, run_info)

    seen: set[str] = set()
    for item in existing_candidates:
        seen.update(candidate_identity(item))
    unique: list[dict[str, Any]] = []
    for item in discovered:
        identity = candidate_identity(item)
        if not identity or not identity.isdisjoint(seen):
            continue
        seen.update(identity)
        unique.append(item)
    fallback_info["candidate_count"] = len(unique)
    fallback_info["used_requests"] = max(0, len(attempts_log) - (max_requests - remaining))
    return unique


def specific_hot_terms(terms: list[str]) -> list[str]:
    generic = GENERIC_HOT_TERMS.union(COMMENTABLE_TERMS, HOT_CONTEXT_RELEVANCE_TERMS, EXPLAINER_TERMS)
    specific = [term for term in terms if term and term not in generic]
    return sorted(specific, key=lambda term: term not in KNOWN_ENTITIES)


def plan_multiplatform_searches(
    hot_context: dict[str, Any], prior_searches: dict | None = None, *, limit: int = 5,
) -> list[tuple[str, str]]:
    prior_searches = prior_searches or {}
    hot_terms = specific_hot_terms(hot_context.get("terms", []))
    hot_query = f"{hot_terms[0]} 明星" if hot_terms else "明星 舞台"
    jobs = [
        ("kuaishou", "明星 娱乐"),
        ("bilibili", "明星 娱乐"),
        ("kuaishou", hot_query),
        ("bilibili", "综艺 名场面"),
        ("kuaishou", "热播剧 演员"),
        ("bilibili", hot_query),
        ("kuaishou", "综艺 名场面"),
        ("bilibili", "演唱会 现场"),
        ("kuaishou", "明星 红毯"),
        ("bilibili", "新剧 主演"),
    ]
    jobs = list(dict.fromkeys(jobs))
    jobs.sort(key=lambda job: prior_searches.get(job[0], {}).get(job[1], 0))
    return jobs[:limit]


def needs_multiplatform_fallback(
    diverse_candidates: list[dict[str, Any]],
    *,
    publish_limit: int,
    reserve_target: int,
) -> bool:
    primary_count = sum(
        int_or_zero(item.get("engagement_tier_rank")) >= 3 for item in diverse_candidates
    )
    return len(diverse_candidates) < max(1, reserve_target) or primary_count < max(1, publish_limit)


def normalize_platform_response(
    platform: str,
    data: Any,
    source_keyword: str,
    source_file: Path,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for record in iter_platform_video_records(platform, data):
        item = normalize_platform_video(platform, record, source_keyword, source_file)
        content_id = str(item.get("aweme_id") or "")
        if not content_id or content_id in seen:
            continue
        seen.add(content_id)
        result.append(item)
    return result


def iter_platform_video_records(platform: str, data: Any) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            if looks_like_platform_video(platform, value):
                records.append(value)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(data)
    return records


def looks_like_platform_video(platform: str, value: dict[str, Any]) -> bool:
    lowered = {str(key).lower(): child for key, child in value.items()}
    if platform == "kuaishou":
        has_id = any(key in lowered for key in ("photo_id", "photoid", "photoidstr"))
        has_video_data = any(
            key in lowered
            for key in ("caption", "title", "photourl", "photo_url", "playurl", "play_url", "duration")
        )
        if not has_id and "id" in lowered:
            has_id = bool(lowered.get("caption") or lowered.get("title")) and any(
                key in lowered
                for key in ("photourl", "photo_url", "playurl", "play_url", "duration", "likecount", "like_count")
            )
        return has_id and has_video_data
    bvid = str(lowered.get("bvid") or lowered.get("param") or "")
    goto = str(lowered.get("goto") or "").lower()
    uri = str(lowered.get("uri") or "").lower()
    has_video_id = (
        bvid.upper().startswith("BV")
        or "bvid" in lowered
        or (bool(bvid) and goto in {"av", "video"})
        or "bilibili://video/" in uri
    )
    return bool(has_video_id and (lowered.get("title") or lowered.get("name")))


def normalize_platform_video(
    platform: str,
    record: dict[str, Any],
    source_keyword: str,
    source_file: Path,
) -> dict[str, Any]:
    if platform == "kuaishou":
        content_id = str(
            find_value_by_alias(record, {"photo_id", "photoid", "photoidstr", "id"}, recursive=False) or ""
        )
        title = clean_search_title(
            find_value_by_alias(record, {"caption", "title", "photo_caption", "photocaption"})
        )
        page_url = f"https://www.kuaishou.com/short-video/{quote(content_id)}" if content_id else ""
    else:
        raw_id = find_value_by_alias(record, {"bvid", "param"}, recursive=False)
        content_id = str(raw_id or "")
        if not content_id.upper().startswith("BV"):
            bvid = find_value_by_alias(record, {"bvid"})
            content_id = str(bvid or content_id)
        if content_id and not content_id.upper().startswith(("BV", "AV")):
            content_id = f"av{content_id}"
        title = clean_search_title(find_value_by_alias(record, {"title", "name"}))
        page_url = f"https://www.bilibili.com/video/{quote(content_id)}" if content_id else ""

    create_time = normalize_timestamp(
        find_value_by_alias(
            record,
            {"create_time", "createtime", "timestamp", "pubdate", "ptime", "publish_time", "publishtime"},
        )
    )
    author_value = find_value_by_alias(
        record,
        {"nickname", "user_name", "username", "author", "owner_name", "up_name", "upname"},
    )
    if author_value in (None, ""):
        author_value = find_value_by_alias(record, {"user", "owner", "user_info", "userinfo"})
    if isinstance(author_value, dict):
        author_value = find_value_by_alias(
            author_value,
            {"nickname", "user_name", "username", "name", "owner_name", "up_name", "upname"},
        )
    author = normalize_space(str(author_value or ""))
    duration_value, duration_key = find_value_and_key_by_alias(
        record,
        {"duration", "duration_ms", "durationms", "video_duration", "photoduration"},
    )
    return {
        "aweme_id": content_id,
        "content_id": content_id,
        "platform": platform,
        "title": title,
        "url": page_url,
        "download_urls": extract_platform_video_urls(record),
        "duration_ms": normalize_duration_ms(duration_value, duration_key, platform),
        "like_count": parse_metric_count(
            find_value_by_alias(record, {"like_count", "likecount", "likes", "like", "digg_count"})
        ),
        "comment_count": parse_metric_count(
            find_value_by_alias(record, {"comment_count", "commentcount", "comments", "reply", "danmaku"})
        ),
        "share_count": parse_metric_count(
            find_value_by_alias(record, {"share_count", "sharecount", "shares", "share"})
        ),
        "collect_count": parse_metric_count(
            find_value_by_alias(record, {"collect_count", "collectcount", "favorite", "favorites"})
        ),
        "play_count": parse_metric_count(
            find_value_by_alias(record, {"play_count", "playcount", "view_count", "viewcount", "views", "play"})
        ),
        "create_time": create_time,
        "create_time_iso": timestamp_iso(create_time),
        "author": author,
        "source_keyword": source_keyword,
        "source_file": str(source_file),
        "provider": "tikhub",
    }


def enrich_bilibili_candidates(
    candidates: list[dict[str, Any]],
    recent_hours: int,
    run_info: dict[str, Any],
    *,
    max_items: int = 20,
) -> None:
    logs: list[dict[str, Any]] = []
    run_info["bilibili_public_detail"] = logs
    now = dt.datetime.now(dt.timezone.utc).timestamp()
    bilibili = [item for item in candidates if item.get("platform") == "bilibili"]
    bilibili.sort(key=lambda item: int_or_zero(item.get("play_count")), reverse=True)
    consecutive_failures = 0
    public_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36"
        ),
        "Referer": "https://www.bilibili.com/",
    }
    timeout = httpx.Timeout(connect=10, read=20, write=10, pool=10)
    with httpx.Client(headers=public_headers, timeout=timeout, follow_redirects=True) as client:
        for item in bilibili[: max(1, max_items)]:
            created = int_or_zero(item.get("create_time"))
            if created and recent_hours > 0 and not 0 <= now - created <= recent_hours * 3600:
                continue
            content_id = str(item.get("content_id") or item.get("aweme_id") or "")
            detail_params: dict[str, str]
            if content_id.upper().startswith("BV"):
                detail_params = {"bvid": content_id}
            elif content_id.lower().startswith("av") and content_id[2:].isdigit():
                detail_params = {"aid": content_id[2:]}
            else:
                continue
            try:
                response = client.get(BILIBILI_PUBLIC_VIEW_URL, params=detail_params)
                response.raise_for_status()
                payload = response.json()
                detail = payload.get("data") if isinstance(payload, dict) else None
                if not isinstance(detail, dict) or payload.get("code") not in (0, "0"):
                    raise ValueError(
                        f"Bilibili detail code={payload.get('code') if isinstance(payload, dict) else '?'}"
                    )
            except (httpx.HTTPError, ValueError) as exc:
                consecutive_failures += 1
                logs.append(
                    {"content_id": content_id, "status": "failed", "error": normalize_space(str(exc))[:300]}
                )
                if consecutive_failures >= 3:
                    break
                continue

            consecutive_failures = 0
            stats = first_dict(detail.get("stat"))
            owner = first_dict(detail.get("owner"))
            canonical_id = str(detail.get("bvid") or content_id)
            item.update(
                {
                    "aweme_id": canonical_id,
                    "content_id": canonical_id,
                    "url": f"https://www.bilibili.com/video/{quote(canonical_id)}",
                    "title": clean_search_title(detail.get("title")) or item.get("title", ""),
                    "author": normalize_space(str(owner.get("name") or item.get("author") or "")),
                    "duration_ms": max(0, int_or_zero(detail.get("duration"))) * 1000,
                    "like_count": int_or_zero(stats.get("like")),
                    "comment_count": int_or_zero(stats.get("reply")) + int_or_zero(stats.get("danmaku")),
                    "share_count": int_or_zero(stats.get("share")),
                    "collect_count": int_or_zero(stats.get("favorite")),
                    "play_count": int_or_zero(stats.get("view")),
                    "create_time": normalize_timestamp(detail.get("pubdate")),
                }
            )
            item["create_time_iso"] = timestamp_iso(int_or_zero(item.get("create_time")))
            logs.append({"content_id": content_id, "status": "enriched"})


def find_value_by_alias(value: Any, aliases: set[str], *, recursive: bool = True) -> Any:
    found, _ = find_value_and_key_by_alias(value, aliases, recursive=recursive)
    return found


def find_value_and_key_by_alias(
    value: Any,
    aliases: set[str],
    *,
    recursive: bool = True,
) -> tuple[Any, str]:
    lowered_aliases = {alias.lower() for alias in aliases}
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).lower() in lowered_aliases and child not in (None, "", [], {}):
                return child, str(key)
        if recursive:
            for child in value.values():
                found, key = find_value_and_key_by_alias(child, lowered_aliases, recursive=True)
                if found not in (None, "", [], {}):
                    return found, key
    elif recursive and isinstance(value, list):
        for child in value:
            found, key = find_value_and_key_by_alias(child, lowered_aliases, recursive=True)
            if found not in (None, "", [], {}):
                return found, key
    return None, ""


def extract_platform_video_urls(record: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    video_keys = {
        "playurl",
        "play_url",
        "photourl",
        "photo_url",
        "mainmvurls",
        "main_mv_urls",
        "downloadurl",
        "download_url",
        "h265url",
        "h265_url",
    }

    def collect(value: Any, *, inside_video_field: bool = False) -> None:
        if isinstance(value, str):
            if inside_video_field and value.startswith(("http://", "https://")):
                urls.append(value)
            return
        if isinstance(value, list):
            for child in value:
                collect(child, inside_video_field=inside_video_field)
            return
        if not isinstance(value, dict):
            return
        for key, child in value.items():
            key_lower = str(key).lower()
            collect(child, inside_video_field=inside_video_field or key_lower in video_keys)

    collect(record)
    return dedupe_keep_order(urls)


def clean_search_title(value: Any) -> str:
    text = re.sub(r"<[^>]+>", "", str(value or ""))
    return normalize_space(text.replace("&quot;", '"').replace("&amp;", "&"))


def normalize_timestamp(value: Any) -> int:
    if isinstance(value, str) and not re.fullmatch(r"\d+(?:\.\d+)?", value.strip()):
        try:
            parsed = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=dt.timezone.utc)
            return int(parsed.timestamp())
        except ValueError:
            return 0
    timestamp = parse_metric_count(value)
    while timestamp > 10_000_000_000:
        timestamp //= 1000
    return timestamp


def normalize_duration_ms(value: Any, key: str, platform: str) -> int:
    if isinstance(value, str) and ":" in value:
        try:
            parts = [int(part) for part in value.strip().split(":")]
        except ValueError:
            return 0
        seconds = 0
        for part in parts:
            seconds = seconds * 60 + part
        return max(0, seconds) * 1000
    numeric = parse_metric_count(value)
    if numeric <= 0:
        return 0
    if "ms" in key.lower() or platform == "kuaishou":
        return numeric
    return numeric * 1000


def parse_metric_count(value: Any) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return max(0, int(value))
    text = normalize_space(str(value or "")).replace(",", "").replace("+", "")
    match = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*([万亿]?)", text)
    if not match:
        return 0
    multiplier = {"": 1, "万": 10_000, "亿": 100_000_000}[match.group(2)]
    return max(0, int(float(match.group(1)) * multiplier))


def request_tikhub_search(
    client: httpx.Client,
    payload: dict[str, Any],
    *,
    keyword: str,
    page: int,
    preferred_endpoint: str,
    request_count: int,
    max_search_requests: int,
    retry_attempts: int,
    run_info: dict[str, Any],
) -> dict[str, Any]:
    """Try current and compatible TikHub search endpoints within one request budget."""
    last_error = "No TikHub endpoint was attempted"
    attempts_log = run_info.setdefault("tikhub_attempts", [])
    endpoints = ordered_search_endpoints(preferred_endpoint, attempts_log)

    for endpoint_name, endpoint_url in endpoints:
        endpoint_payload = compatible_search_payload(payload, endpoint_name)
        for retry_index in range(max(1, retry_attempts)):
            if max_search_requests and request_count >= max_search_requests:
                return {
                    "data": None,
                    "endpoint": endpoint_name,
                    "request_count": request_count,
                    "error": f"TikHub request budget exhausted after {request_count} calls: {last_error}",
                    "fatal": False,
                }

            request_count += 1
            attempt: dict[str, Any] = {
                "keyword": keyword,
                "page": page,
                "endpoint": endpoint_name,
                "request_number": request_count,
                "retry": retry_index + 1,
            }
            try:
                response = client.post(endpoint_url, json=endpoint_payload)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                attempt.update({"outcome": "transport_error", "error": last_error})
                attempts_log.append(attempt)
                if retry_index + 1 < max(1, retry_attempts):
                    sleep_before_retry(retry_index)
                    continue
                break

            attempt["http_status"] = response.status_code
            if 200 <= response.status_code < 300:
                try:
                    data = response.json()
                except ValueError as exc:
                    last_error = f"Invalid JSON response: {exc}"
                    attempt.update({"outcome": "invalid_json", "response": response_preview(response)})
                    attempts_log.append(attempt)
                    if retry_index + 1 < max(1, retry_attempts):
                        sleep_before_retry(retry_index)
                        continue
                    break

                envelope_error = tikhub_envelope_error(data)
                if not envelope_error:
                    attempt["outcome"] = "success"
                    attempts_log.append(attempt)
                    return {
                        "data": data,
                        "endpoint": endpoint_name,
                        "request_count": request_count,
                        "error": "",
                        "fatal": False,
                    }
                last_error = envelope_error
                attempt.update({"outcome": "api_error", "response": compact_response_data(data)})
                attempts_log.append(attempt)
                break

            last_error = f"HTTP {response.status_code}: {response_preview(response)}"
            attempt.update({"outcome": "http_error", "response": response_preview(response)})
            attempts_log.append(attempt)
            if response.status_code in FATAL_TIKHUB_STATUS_CODES:
                return {
                    "data": None,
                    "endpoint": endpoint_name,
                    "request_count": request_count,
                    "error": last_error,
                    "fatal": True,
                }
            if response.status_code in RETRYABLE_TIKHUB_STATUS_CODES and retry_index + 1 < max(1, retry_attempts):
                sleep_before_retry(retry_index)
                continue
            break

    return {
        "data": None,
        "endpoint": endpoints[-1][0],
        "request_count": request_count,
        "error": last_error,
        "fatal": False,
    }


def ordered_search_endpoints(
    preferred_endpoint: str,
    attempts_log: list[dict[str, Any]] | None = None,
) -> list[tuple[str, str]]:
    attempts_log = attempts_log or []
    successful = {attempt.get("endpoint") for attempt in attempts_log if attempt.get("outcome") == "success"}
    incompatible = {
        attempt.get("endpoint")
        for attempt in attempts_log
        if attempt.get("endpoint") in {"video_v2", "video_v1"}
        and attempt.get("outcome") == "http_error"
        and attempt.get("http_status") in {400, 404, 405, 422}
    } - successful
    # A later keyword failure does not invalidate an endpoint that worked in
    # this run. Only stop re-probing video APIs that have never succeeded.
    endpoints = list(TIKHUB_VIDEO_SEARCH_ENDPOINTS)
    return sorted(
        (item for item in endpoints if item[0] not in incompatible),
        key=lambda item: 0 if item[0] == preferred_endpoint else 1,
    )


def compatible_search_payload(payload: dict[str, Any], endpoint_name: str) -> dict[str, Any]:
    compatible = dict(payload)
    if endpoint_name == "general_v1":
        compatible["content_type"] = "0"
    return compatible


def sleep_before_retry(retry_index: int) -> None:
    time.sleep(min(2 ** retry_index, 4))


def response_preview(response: httpx.Response) -> str:
    try:
        return json.dumps(compact_response_data(response.json()), ensure_ascii=False)[:1000]
    except ValueError:
        return normalize_space(response.text)[:1000] or "empty response body"


def compact_response_data(data: Any) -> Any:
    if not isinstance(data, dict):
        return str(data)[:1000]
    keys = ("code", "status_code", "message", "message_zh", "detail", "request_id")
    compact = {key: data.get(key) for key in keys if data.get(key) not in (None, "")}
    nested = data.get("data")
    if isinstance(nested, dict):
        nested_compact = {key: nested.get(key) for key in keys if nested.get(key) not in (None, "")}
        if nested_compact:
            compact["data"] = nested_compact
    return compact or {"response": normalize_space(json.dumps(data, ensure_ascii=False))[:800]}


def tikhub_envelope_error(data: Any) -> str:
    if not isinstance(data, dict):
        return "TikHub response was not a JSON object"
    code = data.get("code")
    if code not in (None, 0, "0", 200, "200"):
        return f"TikHub API code {code}: {compact_response_data(data)}"
    nested = data.get("data")
    if code in (200, "200") and nested is None:
        return f"TikHub returned an empty data payload: {compact_response_data(data)}"
    if isinstance(nested, dict):
        status_code = nested.get("status_code")
        if status_code not in (None, 0, "0"):
            return f"Upstream status {status_code}: {compact_response_data(data)}"
    return ""


def iter_aweme_infos(data: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            aweme = value.get("aweme_info")
            if isinstance(aweme, dict):
                found.append(aweme)
            elif looks_like_aweme(value):
                found.append(value)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(data)
    return found


def looks_like_aweme(value: dict[str, Any]) -> bool:
    return bool(value.get("aweme_id") and (value.get("video") or value.get("statistics")))


def normalize_aweme(aweme: dict[str, Any], source_keyword: str, source_dir: Path) -> dict[str, Any]:
    stats = first_dict(aweme.get("statistics"), aweme.get("stats"))
    author = first_dict(aweme.get("author"))
    video = first_dict(aweme.get("video"))
    aweme_id = str(aweme.get("aweme_id") or aweme.get("id") or aweme.get("item_id") or "")
    title = str(aweme.get("desc") or aweme.get("title") or aweme.get("caption") or "").strip()
    share_url = (
        aweme.get("share_url")
        or nested_get(aweme, ["share_info", "share_url"])
        or nested_get(aweme, ["share_info", "url"])
        or ""
    )
    if not share_url and aweme_id:
        share_url = f"https://www.douyin.com/video/{aweme_id}"
    media_urls = extract_aweme_media_urls(aweme)
    rejection = ""
    # A note may still contain video.play_addr: it is commonly the slideshow's
    # background music. Cover/thumbnail fields alone are not image-post evidence.
    if int_or_zero(aweme.get("aweme_type")) == 68 or aweme.get("image_post_info"):
        rejection = "explicit image post"
    elif media_urls and all(explicit_nonvideo_url_kind(url) for url in media_urls):
        rejection = "only audio/image download URLs"
    return {
        "aweme_id": aweme_id,
        "content_id": aweme_id,
        "platform": "douyin",
        "title": title,
        "url": str(share_url),
        "download_urls": [url for url in media_urls if not explicit_nonvideo_url_kind(url)],
        "media_rejection_reason": rejection,
        "duration_ms": int_or_zero(video.get("duration") or aweme.get("duration")),
        "like_count": int_or_zero(stats.get("digg_count") or stats.get("like_count")),
        "comment_count": int_or_zero(stats.get("comment_count")),
        "share_count": int_or_zero(stats.get("share_count")),
        "collect_count": int_or_zero(stats.get("collect_count")),
        "play_count": int_or_zero(stats.get("play_count")),
        "create_time": int_or_zero(aweme.get("create_time")),
        "create_time_iso": timestamp_iso(int_or_zero(aweme.get("create_time"))),
        "author": str(author.get("nickname") or author.get("unique_id") or ""),
        "source_keyword": source_keyword,
        "source_file": str(source_dir),
        "provider": "tikhub",
    }


def extract_aweme_media_urls(aweme: dict[str, Any]) -> list[str]:
    video = first_dict(aweme.get("video"))
    urls: list[str] = []

    def add_addr(addr: Any) -> None:
        if not isinstance(addr, dict):
            return
        value = addr.get("url_list") or addr.get("url_list_264") or addr.get("url_list_265")
        if isinstance(value, list):
            urls.extend(str(url) for url in value if url)
        elif isinstance(value, str):
            urls.append(value)

    for key in ("play_addr_h264", "play_addr", "download_addr"):
        add_addr(video.get(key))
    for bit_rate in video.get("bit_rate") or []:
        if isinstance(bit_rate, dict):
            add_addr(bit_rate.get("play_addr"))
            add_addr(bit_rate.get("play_addr_265"))
    return dedupe_keep_order([url for url in urls if url.startswith(("http://", "https://"))])


def explicit_nonvideo_url_kind(url: str) -> str:
    """Recognize affirmative audio/image signals while retaining opaque CDN URLs."""
    try:
        parsed = urlsplit(url)
    except ValueError:
        return ""
    extension = Path(unquote(parsed.path)).suffix.lower()
    if extension in AUDIO_EXTENSIONS:
        return "audio"
    if extension in IMAGE_EXTENSIONS:
        return "image"
    for key, values in parse_qs(parsed.query).items():
        if key.lower() not in {"mime_type", "mime", "content_type", "content-type"}:
            continue
        for value in values:
            lowered = value.lower()
            if lowered.startswith(("audio/", "audio_")):
                return "audio"
            if lowered.startswith(("image/", "image_")):
                return "image"
    return ""


def extract_video_urls(aweme: dict[str, Any]) -> list[str]:
    return [url for url in extract_aweme_media_urls(aweme) if not explicit_nonvideo_url_kind(url)]


def candidate_media_rejection_reason(item: dict[str, Any]) -> str:
    rejection = str(item.get("media_rejection_reason") or "")
    if rejection:
        return rejection
    try:
        page_path = unquote(urlsplit(str(item.get("url") or "")).path).lower()
    except ValueError:
        page_path = ""
    if str(item.get("platform") or "douyin") == "douyin" and re.search(r"/(?:share/)?note(?:/|$)", page_path):
        return "Douyin image-note page"
    urls = [url for url in item.get("download_urls") or [] if isinstance(url, str) and url]
    if urls and all(explicit_nonvideo_url_kind(url) for url in urls):
        return "only audio/image download URLs"
    return ""


def select_candidates(
    candidates: list[dict[str, Any]],
    limit: int,
    recent_hours: int,
    primary_min_likes: int,
    fallback_min_likes: int,
    emergency_min_likes: int,
    min_duration_seconds: int,
    target_min_duration_seconds: int,
    max_duration_seconds: int,
    must_include_terms: str,
    exclude_terms: str,
    processed_ids: set[str],
    hot_context: dict[str, Any],
) -> list[dict[str, Any]]:
    scoped = [item for item in candidates if not candidate_media_rejection_reason(item)]
    if processed_ids:
        scoped = [item for item in scoped if candidate_identity(item).isdisjoint(processed_ids)]
    # Duration is a soft ranking preference. Very short videos can still win when
    # engagement and topic fit are strong.
    if max_duration_seconds > 0:
        max_duration_ms = max_duration_seconds * 1000
        scoped = [
            item
            for item in scoped
            if not item.get("duration_ms") or int_or_zero(item.get("duration_ms")) <= max_duration_ms
        ]
    include_terms = dedupe_keep_order(
        split_terms(must_include_terms)
        + [normalize_space(str(term)) for term in hot_context.get("terms", []) or []]
    )
    exclude_terms_list = split_terms(exclude_terms)
    if exclude_terms_list:
        scoped = [
            item for item in scoped
            if not any(term in candidate_editorial_text(item) for term in exclude_terms_list)
        ]
    if include_terms:
        scoped = [item for item in scoped if matches_any_term(item, include_terms)]

    recent = []
    now = dt.datetime.now(dt.timezone.utc).timestamp()
    for item in scoped:
        created = int_or_zero(item.get("create_time"))
        if recent_hours <= 0 or (created and 0 <= now - created <= recent_hours * 3600):
            recent.append(item)
    if recent_hours > 0:
        scoped = recent

    emergency_min_likes = min(max(0, int(emergency_min_likes)), max(0, int(fallback_min_likes)))
    ranked_pool = [item for item in scoped if not likely_face_explainer(item)]
    hot_terms = [str(term) for term in hot_context.get("terms", []) if str(term).strip()]

    eligible: list[dict[str, Any]] = []
    for item in ranked_pool:
        tier, tier_rank, signal = classify_engagement(
            item,
            primary_min_likes=primary_min_likes,
            fallback_min_likes=fallback_min_likes,
            emergency_min_likes=emergency_min_likes,
        )
        if tier_rank <= 0:
            continue
        item["engagement_tier"] = tier
        item["engagement_tier_rank"] = tier_rank
        item["engagement_signal"] = signal
        score_candidate(item, hot_terms, primary_min_likes, target_min_duration_seconds)
        eligible.append(item)
    return sorted(
        eligible,
        key=lambda item: (
            int_or_zero(item.get("engagement_tier_rank")),
            float(item.get("quality_score") or 0),
            int_or_zero(item.get("like_count")),
            int_or_zero(item.get("comment_count")) + int_or_zero(item.get("share_count")),
            int_or_zero(item.get("play_count")),
        ),
        reverse=True,
    )[: max(0, limit)]


def classify_engagement(
    item: dict[str, Any],
    *,
    primary_min_likes: int,
    fallback_min_likes: int,
    emergency_min_likes: int,
) -> tuple[str, int, str]:
    likes = int_or_zero(item.get("like_count"))
    plays = int_or_zero(item.get("play_count"))
    interactions = (
        int_or_zero(item.get("comment_count"))
        + int_or_zero(item.get("share_count"))
        + int_or_zero(item.get("collect_count"))
    )
    if likes >= max(0, int(primary_min_likes)):
        return "primary", 3, f"likes={likes}"
    if item.get("platform") == "bilibili" and plays >= 500_000 and interactions >= 1_500:
        return "primary", 3, f"plays={plays}, interactions={interactions}"
    if likes >= max(0, int(fallback_min_likes)):
        return "fallback", 2, f"likes={likes}"
    if item.get("platform") == "bilibili" and plays >= 100_000 and interactions >= 300:
        return "fallback", 2, f"plays={plays}, interactions={interactions}"
    if likes >= max(0, int(emergency_min_likes)):
        return "emergency", 1, f"likes={likes}"
    return "ineligible", 0, f"likes={likes}, plays={plays}, interactions={interactions}"


def collect_hot_context(args: argparse.Namespace, reports_dir: Path) -> dict[str, Any]:
    provider = str(getattr(args, "hot_context_provider", "auto") or "auto")
    context: dict[str, Any] = {
        "available": False,
        "provider": provider,
        "terms": [],
        "items": [],
        "errors": [],
        "sources": [],
    }
    if not args.hot_context:
        return context

    max_items = max(1, int(args.hot_context_max_items))
    timeout = httpx.Timeout(connect=10, read=25, write=15, pool=10)
    headers = {"User-Agent": "kc-entertain-hot-context/1.0"}
    with httpx.Client(headers=headers, timeout=timeout, follow_redirects=True) as client:
        tavily_configured = bool(os.environ.get("TAVILY_API_KEY", "").strip())
        use_tavily = provider == "tavily" or (provider == "auto" and tavily_configured)
        if use_tavily:
            context["items"].extend(fetch_tavily_context(client, max_items, context))
        else:
            context["items"].extend(fetch_hotspot_assistant_context(client, max_items, context))
            for query in HOT_CONTEXT_QUERIES:
                if len(context["items"]) >= max_items:
                    break
                context["items"].extend(fetch_bing_context(client, query, max_items - len(context["items"]), context))
                if len(context["items"]) >= max_items:
                    break
                context["items"].extend(fetch_gdelt_context(client, query, max_items - len(context["items"]), context))
            if len(context["items"]) < max_items:
                for query in HOT_CONTEXT_QUERIES[:2]:
                    if len(context["items"]) >= max_items:
                        break
                    context["items"].extend(
                        fetch_jina_search_context(client, query, max_items - len(context["items"]), context)
                    )

    context["items"] = dedupe_hot_items(context["items"])[:max_items]
    context["terms"] = extract_hot_terms(context["items"])[:20]
    context["available"] = bool(context["items"])
    write_json(reports_dir / "hot_context.json", context)
    tavily_usage = context.get("tavily_usage") if isinstance(context.get("tavily_usage"), dict) else {}
    print(
        "Hot context: "
        f"provider={provider} available={context['available']} items={len(context['items'])} "
        f"terms={len(context['terms'])} tavily_credits={int_or_zero(tavily_usage.get('credits'))} "
        f"errors={len(context['errors'])}",
        flush=True,
    )
    return context


def fetch_tavily_context(
    client: httpx.Client,
    max_items: int,
    context: dict[str, Any],
) -> list[dict[str, str]]:
    key = os.environ.get("TAVILY_API_KEY", "").strip()
    if not key:
        context["errors"].append({"source": "tavily", "error": "TAVILY_API_KEY is not configured"})
        return []
    beijing_today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat()
    items: list[dict[str, str]] = []
    discarded_count = 0
    usage_summary: dict[str, Any] = {"credits": 0, "request_count": 0, "requests": []}
    queries = [
        f"{beijing_today} 今日内娱明星热搜 综艺热播剧 娱乐圈热议",
        "今日微博热搜 娱乐明星 演唱会 红毯 综艺 新剧",
    ]
    for query in queries:
        payload = {
            "query": query,
            "topic": "general",
            "country": "china",
            "time_range": "day",
            "search_depth": "basic",
            "max_results": min(10, max(1, max_items)),
            "include_answer": False,
            "include_raw_content": False,
            "include_images": False,
            "include_usage": True,
            "include_domains": TAVILY_ENTERTAINMENT_DOMAINS,
        }
        try:
            response = client.post(
                TAVILY_SEARCH_URL,
                json=payload,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            )
            response.raise_for_status()
            data = response.json()
        except Exception as exc:  # noqa: BLE001
            usage_summary["request_count"] += 1
            usage_summary["requests"].append({"query": query, "error": normalize_space(str(exc))[:300]})
            context["errors"].append({"source": "tavily", "query": query, "error": str(exc)})
            continue

        usage = data.get("usage") if isinstance(data, dict) else None
        credits = int_or_zero(usage.get("credits")) if isinstance(usage, dict) else 0
        usage_summary["credits"] += credits
        usage_summary["request_count"] += 1
        usage_summary["requests"].append(
            {
                "query": query,
                "credits": credits,
                "response_time": data.get("response_time") if isinstance(data, dict) else None,
                "request_id": data.get("request_id") if isinstance(data, dict) else None,
            }
        )
        results = (data.get("results") or []) if isinstance(data, dict) else []
        for value in results:
            if not isinstance(value, dict):
                continue
            if not tavily_entertainment_result(value) or not tavily_recent_result(value):
                discarded_count += 1
                continue
            published_date = normalize_space(str(value.get("published_date") or ""))
            content = normalize_space(str(value.get("content") or ""))
            items.append(
                {
                    "source": "tavily",
                    "query": query,
                    "title": normalize_space(str(value.get("title") or ""))[:240],
                    "snippet": normalize_space(f"{published_date} {content}")[:1000],
                    "url": str(value.get("url") or "")[:500],
                }
            )
            if len(items) >= max_items:
                break
        if len(items) >= max_items or specific_hot_terms(extract_hot_terms(items)):
            break
    context["tavily_usage"] = usage_summary
    context["tavily_discarded_result_count"] = discarded_count
    if items:
        context["sources"].append("tavily")
    else:
        context["errors"].append(
            {
                "source": "tavily",
                "queries": queries,
                "error": "No China entertainment result passed relevance checks",
            }
        )
    return items


def tavily_entertainment_result(value: dict[str, Any]) -> bool:
    title = normalize_space(str(value.get("title") or ""))
    text = normalize_space(f"{title} {value.get('content', '')}")
    celebrity_match = any(entity in text for entity in CELEBRITY_ENTITIES)
    if any(term in title for term in HOT_CONTEXT_NEGATIVE_TITLE_TERMS) and not celebrity_match:
        return False
    return celebrity_match or any(term in title for term in HOT_CONTEXT_RELEVANCE_TERMS)


def tavily_recent_result(
    value: dict[str, Any],
    *,
    now: dt.datetime | None = None,
    recent_hours: int = 24,
) -> bool:
    title = normalize_space(str(value.get("title") or ""))
    if any(term in title for term in HOT_CONTEXT_STATIC_TITLE_TERMS):
        return False
    beijing_tz = dt.timezone(dt.timedelta(hours=8))
    reference = now or dt.datetime.now(beijing_tz)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=beijing_tz)
    else:
        reference = reference.astimezone(beijing_tz)

    published = normalize_space(str(value.get("published_date") or ""))
    if published:
        try:
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", published):
                return dt.date.fromisoformat(published) == reference.date()
            parsed = dt.datetime.fromisoformat(published.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=beijing_tz)
            age = reference - parsed.astimezone(beijing_tz)
            return dt.timedelta(0) <= age <= dt.timedelta(hours=max(1, recent_hours))
        except ValueError:
            pass

    dated_hour = re.search(r"(20\d{2})年(\d{1,2})月(\d{1,2})日(\d{1,2})时", title)
    if dated_hour:
        try:
            parsed = dt.datetime(*(int(part) for part in dated_hour.groups()), tzinfo=beijing_tz)
        except ValueError:
            return False
        age = reference - parsed
        return dt.timedelta(0) <= age <= dt.timedelta(hours=max(1, recent_hours))

    dated_day = re.search(r"(20\d{2})年(\d{1,2})月(\d{1,2})日", title)
    if dated_day:
        try:
            parsed_date = dt.date(*(int(part) for part in dated_day.groups()))
        except ValueError:
            return False
        return parsed_date == reference.date()
    return True


def fetch_hotspot_assistant_context(
    client: httpx.Client,
    max_items: int,
    context: dict[str, Any],
) -> list[dict[str, str]]:
    url = os.environ.get("HOTSPOT_ASSISTANT_API_URL", "").strip() or os.environ.get("HOTSPOT_API_URL", "").strip()
    if not url:
        return []
    headers = {}
    key = os.environ.get("HOTSPOT_ASSISTANT_API_KEY", "").strip() or os.environ.get("HOTSPOT_API_KEY", "").strip()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    payload = {"category": "entertainment", "window": "30d", "limit": max_items}
    try:
        response = client.post(url, json=payload, headers=headers)
        if response.status_code in {404, 405}:
            response = client.get(url, params=payload, headers=headers)
        response.raise_for_status()
        items = normalize_hot_payload(response.json(), "hotspot_assistant")[:max_items]
        if items:
            context["sources"].append("hotspot_assistant")
        return items
    except Exception as exc:  # noqa: BLE001
        context["errors"].append({"source": "hotspot_assistant", "error": str(exc)})
        return []


def fetch_bing_context(
    client: httpx.Client,
    query: str,
    max_items: int,
    context: dict[str, Any],
) -> list[dict[str, str]]:
    key = os.environ.get("BING_SEARCH_API_KEY", "").strip() or os.environ.get("BING_SUBSCRIPTION_KEY", "").strip()
    if not key or max_items <= 0:
        return []
    endpoint = os.environ.get("BING_SEARCH_ENDPOINT", "https://api.bing.microsoft.com/v7.0/search").strip()
    headers = {"Ocp-Apim-Subscription-Key": key}
    params = {"q": query, "mkt": "zh-CN", "count": min(10, max_items), "freshness": "Month", "textDecorations": False}
    try:
        response = client.get(endpoint, headers=headers, params=params)
        response.raise_for_status()
        data = response.json()
    except Exception as exc:  # noqa: BLE001
        context["errors"].append({"source": "bing", "query": query, "error": str(exc)})
        return []
    items = []
    for value in nested_get(data, ["webPages", "value"]) or []:
        if not isinstance(value, dict):
            continue
        items.append(
            {
                "source": "bing",
                "query": query,
                "title": str(value.get("name") or "")[:160],
                "snippet": str(value.get("snippet") or "")[:420],
                "url": str(value.get("url") or "")[:260],
            }
        )
        if len(items) >= max_items:
            break
    if items:
        context["sources"].append("bing")
    return items


def fetch_gdelt_context(
    client: httpx.Client,
    query: str,
    max_items: int,
    context: dict[str, Any],
) -> list[dict[str, str]]:
    if max_items <= 0:
        return []
    params = {
        "query": query,
        "mode": "ArtList",
        "format": "json",
        "maxrecords": min(10, max_items),
        "timespan": "30d",
        "sort": "HybridRel",
    }
    try:
        response = client.get("https://api.gdeltproject.org/api/v2/doc/doc", params=params)
        response.raise_for_status()
        data = response.json()
    except Exception as exc:  # noqa: BLE001
        context["errors"].append({"source": "gdelt", "query": query, "error": str(exc)})
        return []
    items = []
    for value in data.get("articles") or []:
        if not isinstance(value, dict):
            continue
        items.append(
            {
                "source": "gdelt",
                "query": query,
                "title": str(value.get("title") or "")[:160],
                "snippet": str(value.get("seendate") or value.get("domain") or "")[:420],
                "url": str(value.get("url") or "")[:260],
            }
        )
        if len(items) >= max_items:
            break
    if items:
        context["sources"].append("gdelt")
    return items


def fetch_jina_search_context(
    client: httpx.Client,
    query: str,
    max_items: int,
    context: dict[str, Any],
) -> list[dict[str, str]]:
    if max_items <= 0:
        return []
    try:
        response = client.get(f"https://s.jina.ai/{quote(query)}")
        response.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        context["errors"].append({"source": "jina_search", "query": query, "error": str(exc)})
        return []
    items = parse_search_markdown(response.text, query, "jina_search")[:max_items]
    if items:
        context["sources"].append("jina_search")
    return items


def parse_search_markdown(text: str, query: str, source: str) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    blocks = re.split(r"\n\s*\d+\.\s+", text)
    for block in blocks:
        title_match = re.search(r"Title:\s*(.+)", block)
        url_match = re.search(r"URL:\s*(.+)", block)
        snippet_match = re.search(r"Snippet:\s*(.+)", block, flags=re.S)
        if not title_match:
            continue
        items.append(
            {
                "source": source,
                "query": query,
                "title": normalize_space(title_match.group(1))[:160],
                "snippet": normalize_space(snippet_match.group(1) if snippet_match else "")[:420],
                "url": normalize_space(url_match.group(1) if url_match else "")[:260],
            }
        )
        if len(items) >= 8:
            break
    return items


def normalize_hot_payload(data: Any, source: str) -> list[dict[str, str]]:
    values: list[dict[str, str]] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            title = value.get("title") or value.get("name") or value.get("word") or value.get("keyword") or value.get("topic")
            snippet = value.get("summary") or value.get("desc") or value.get("description") or value.get("snippet") or ""
            url = value.get("url") or value.get("link") or ""
            if title:
                values.append(
                    {
                        "source": source,
                        "query": "hotspot_assistant",
                        "title": str(title)[:160],
                        "snippet": str(snippet)[:420],
                        "url": str(url)[:260],
                    }
                )
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(data)
    return values


def dedupe_hot_items(items: list[dict[str, str]]) -> list[dict[str, str]]:
    result = []
    seen = set()
    for item in items:
        key = (item.get("title", ""), item.get("url", ""))
        if key in seen or not normalize_space(str(item.get("title") or item.get("snippet") or "")):
            continue
        seen.add(key)
        result.append(item)
    return result


def extract_hot_terms(items: list[dict[str, str]]) -> list[str]:
    terms: list[str] = []
    for item in items:
        title = normalize_space(str(item.get("title") or ""))
        terms.extend(entity for entity in KNOWN_ENTITIES if entity in title)
        terms.extend(re.findall(r"《([^》]{2,12})》", title))
        terms.extend(re.findall(r"#([^#\s，。！？、]{2,12})", title))
        for pattern in (
            r"^(?:最新)?([\u4e00-\u9fff]{2,4})(?:\s*[-—]|实时滚动|相关热门)",
            r"聚合所有([\u4e00-\u9fff]{2,4})相关",
        ):
            match = re.search(pattern, title)
            if match:
                terms.append(match.group(1))
    joined = "\n".join(f"{item.get('title', '')} {item.get('snippet', '')}" for item in items)
    for entity in KNOWN_ENTITIES:
        if entity in joined:
            terms.append(entity)
    terms.extend(re.findall(r"《([^》]{2,12})》", joined))
    terms.extend(re.findall(r"#([^#\s，。！？、]{2,12})", joined))
    for match in re.findall(
        r"(?<![\u4e00-\u9fff])([\u4e00-\u9fff]{2,4})(?=回应|官宣|发文|现身|直播|道歉|获奖|上热搜|登热搜|红毯|演唱会)",
        joined,
    ):
        terms.append(match)
    for match in re.findall(r"[\u4e00-\u9fff]{2,8}(?:开播|定档|杀青|路透|热播|收官|官宣|热议)", joined):
        terms.append(match)
    return dedupe_keep_order([normalize_space(term).strip("《》#：:，。") for term in terms if len(term.strip()) >= 2])


def extract_douyin_hot_terms(candidates: list[dict[str, Any]], max_terms: int = 20) -> list[str]:
    terms: list[str] = []
    ranked = sorted(
        candidates,
        key=lambda item: (int_or_zero(item.get("like_count")), int_or_zero(item.get("comment_count"))),
        reverse=True,
    )
    for item in ranked[:80]:
        text = candidate_text(item)
        terms.extend(entity for entity in KNOWN_ENTITIES if entity in text)
        terms.extend(re.findall(r"《([^》]{2,16})》", text))
        terms.extend(re.findall(r"#([^#\s，。！？、@]{2,16})", text))
    cleaned = []
    for term in terms:
        value = normalize_space(str(term)).strip("《》#：:，。")
        if 2 <= len(value) <= 16 and value not in GENERIC_HOT_TERMS:
            cleaned.append(value)
    return dedupe_keep_order(cleaned)[: max(1, max_terms)]


def enrich_hot_context_from_candidates(hot_context: dict[str, Any], candidates: list[dict[str, Any]]) -> None:
    external_terms = [str(term) for term in hot_context.get("terms", []) if str(term).strip()]
    douyin_terms = extract_douyin_hot_terms(candidates)
    hot_context["external_terms"] = external_terms
    hot_context["douyin_terms"] = douyin_terms
    hot_context["terms"] = dedupe_keep_order(external_terms + douyin_terms)[:20]
    if douyin_terms:
        hot_context.setdefault("sources", []).append("douyin_search_metadata")
    hot_context["sources"] = dedupe_keep_order(hot_context.get("sources", []))
    hot_context["available"] = bool(hot_context.get("items") or douyin_terms)


def load_search_history(filename: str | None, output_date: str) -> dict:
    if filename:
        try:
            history = json.loads(Path(filename).read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return {}
        if isinstance(history, dict) and history.get("output_date") == output_date:
            return history
    return {}


def plan_search_keywords(
    args: argparse.Namespace, seeds: list[str], hot_context: dict[str, Any],
    prior_keywords: dict[str, int] | None = None,
) -> list[str]:
    prior_keywords = prior_keywords or {}
    hot_keywords: list[str] = []
    for term in specific_hot_terms(hot_context.get("terms", [])):
        term = normalize_space(str(term))
        if not term:
            continue
        if term in KNOWN_ENTITIES:
            hot_keywords.append(f"{term} 热议")
        elif len(term) <= 8:
            hot_keywords.append(f"{term} 明星")
    hot_keywords = dedupe_keep_order(hot_keywords)
    broad_keywords = dedupe_keep_order(seeds)
    if not broad_keywords:
        broad_keywords = ["娱乐", "明星", "娱乐圈", "综艺", "热播剧 演员"]
    hot_keywords.sort(key=lambda keyword: prior_keywords.get(keyword, 0))
    broad_keywords.sort(key=lambda keyword: prior_keywords.get(keyword, 0))
    overall_limit = max(1, int(args.max_search_requests) or 5)
    request_limit = min(
        overall_limit,
        max(1, int(getattr(args, "douyin_search_requests", overall_limit)) or overall_limit),
    )
    broad_reserve = min(len(broad_keywords), max(1, math.ceil(request_limit * 0.8)))
    keywords = hot_keywords[: request_limit - broad_reserve] + broad_keywords[:broad_reserve]
    keywords.extend(hot_keywords[request_limit - broad_reserve :])
    keywords.extend(broad_keywords[broad_reserve:])
    return dedupe_keep_order(keywords)[:request_limit]


def score_candidate(
    item: dict[str, Any],
    hot_terms: list[str],
    primary_min_likes: int,
    target_min_duration_seconds: int,
) -> None:
    text = candidate_text(item)
    likes = int_or_zero(item.get("like_count"))
    comments = int_or_zero(item.get("comment_count"))
    shares = int_or_zero(item.get("share_count"))
    plays = int_or_zero(item.get("play_count"))
    duration = duration_seconds(item)
    known = matched_known_entities(item, hot_terms)
    hot_matches = [term for term in hot_terms if term and term in text]
    comment_terms = [term for term in COMMENTABLE_TERMS if term in text]
    low_signal = [term for term in LOW_SIGNAL_TERMS if term in text]
    editorial_text = candidate_editorial_text(item).lower()
    explainer_terms = [term for term in EXPLAINER_TERMS if term.lower() in editorial_text]
    clip_cues = [term for term in STAR_CLIP_CUES if term in text]
    comment_ratio = comments / max(1, likes)
    created = int_or_zero(item.get("create_time"))
    now = dt.datetime.now(dt.timezone.utc).timestamp()
    age_hours = max(0.0, (now - created) / 3600) if created else 999.0
    freshness_score = max(0.0, 18.0 - age_hours * 0.75)

    score = math.log10(max(likes, 1)) * 18
    score += math.log10(max(comments, 1)) * 12
    score += math.log10(max(shares, 1)) * 6
    score += math.log10(max(plays, 1)) * 2
    score += min(18, comment_ratio * 180)
    score += freshness_score
    if likes >= primary_min_likes:
        score += 14
    if known:
        score += 18 + min(10, len(known) * 3)
    if hot_matches:
        score += 16 + min(12, len(hot_matches) * 4)
    if comment_terms:
        score += 10 + min(12, len(comment_terms) * 3)
    if duration:
        if duration >= target_min_duration_seconds:
            score += 8
        elif duration >= 35:
            score += 2
        else:
            score -= 8
    if low_signal:
        score -= 18
    if explainer_terms and not clip_cues:
        score -= 42
    elif explainer_terms:
        score -= 16
    if clip_cues:
        score += 10

    item["quality_score"] = round(score, 3)
    item["age_hours"] = round(age_hours, 2)
    item["freshness_score"] = round(freshness_score, 3)
    item["known_entities"] = known[:8]
    item["hot_context_matches"] = hot_matches[:8]
    item["commentability_terms"] = comment_terms[:8]
    item["low_signal_terms"] = low_signal[:8]
    item["explainer_terms"] = explainer_terms[:8]
    item["star_clip_cues"] = clip_cues[:8]
    if explainer_terms:
        item["clip_type"] = "likely_face_explainer"
    elif clip_cues:
        item["clip_type"] = "likely_star_clip"
    else:
        item["clip_type"] = "metadata_entertainment_clip"


def deepseek_candidate_review(
    args: argparse.Namespace,
    selected: list[dict[str, Any]],
    hot_context: dict[str, Any],
    run_info: dict[str, Any],
) -> list[dict[str, Any]]:
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not args.deepseek_candidate_review or not api_key or not selected:
        return selected[: review_return_count(args)]
    review_items = selected[: max(1, int(args.deepseek_candidate_review_count))]
    compact_items = [
        {
            "aweme_id": item.get("aweme_id"),
            "platform": item.get("platform", "douyin"),
            "title": item.get("title"),
            "author": item.get("author"),
            "likes": item.get("like_count"),
            "comments": item.get("comment_count"),
            "shares": item.get("share_count"),
            "plays": item.get("play_count"),
            "engagement_tier": item.get("engagement_tier"),
            "engagement_signal": item.get("engagement_signal"),
            "duration_seconds": duration_seconds(item),
            "create_time": item.get("create_time_iso"),
            "age_hours": item.get("age_hours"),
            "known_entities": item.get("known_entities", []),
            "primary_celebrities": item.get("primary_celebrities", []),
            "hot_context_matches": item.get("hot_context_matches", []),
            "commentability_terms": item.get("commentability_terms", []),
            "explainer_terms": item.get("explainer_terms", []),
            "star_clip_cues": item.get("star_clip_cues", []),
            "clip_type": item.get("clip_type", ""),
            "quality_score": item.get("quality_score"),
        }
        for item in review_items
    ]
    messages = [
            {
                "role": "system",
                "content": (
                    "You are KC娱乐's cloud source-selection editor. "
                    "Choose videos with real entertainment heat, recognizable stars/shows/films, and comment potential. "
                    "Prefer the freshest 10k+ like clips. Allow 1k+ likes only when the topic is clearly strong; "
                    "for Bilibili, accept the supplied equivalent high-play/high-interaction tier. "
                    "Reject face-to-camera bloggers/commentators explaining entertainment news. "
                    "Do not reward unknown low-context clips, generic compilations, wallpaper/card videos, or dummy reversal bait. "
                    "Evaluate every supplied candidate and return exactly one verdict for every candidate; do not omit IDs. "
                    "Use only the provided hot-context/search evidence and metadata; do not invent names. "
                    "Return one valid JSON object only, with a top-level items array."
                ),
            },
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "goal": "Audit and rank every KC娱乐 source candidate, keeping quality reserves for 5 final videos.",
                        "selection_rules": [
                            "必须是过去24小时内发布；同档互动接近时优先更新鲜的。",
                            "至少千赞，优先万赞；B站可采用候选中已标记的高播放+高互动等价档。",
                            "明星/综艺/影视实体越明确越好。",
                            "能刺激评论区讨论的优先：争议、反差、对比、演技/妆造/番位/CP、路人评价、名场面。",
                            "只要娱乐明星/综艺/影视切片，不要单个博主露脸讲解、娱评、盘点、吃瓜解说。",
                            "标题或描述像模板、卡点、壁纸、无水印素材的降权。",
                            "时长只是软偏好，不是硬性淘汰。",
                            "识别每条视频的主要明星；最终同一明星最多出现2条。",
                            "必须逐条返回所有候选ID；不合格的标 discard=true，不能直接省略。",
                        ],
                        "hot_context_terms": hot_context.get("terms", []),
                        "hot_context_items": hot_context.get("items", [])[:10],
                        "candidates": compact_items,
                        "output_json_schema": {
                            "items": [
                                {
                                    "aweme_id": "candidate id",
                                    "editor_score": "number from 0 to 100",
                                    "comment_hook": "short discussion hook",
                                    "reason": "short selection reason",
                                    "primary_celebrities": ["celebrity names explicitly supported by metadata"],
                                    "verified_entities": ["supported entity names"],
                                    "discard": False,
                                }
                            ]
                        },
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            },
        ]
    try:
        report = request_deepseek_json(
            api_key,
            messages,
            temperature=0.15,
            max_tokens=8192,
            timeout=90,
        )
    except Exception as exc:  # noqa: BLE001
        run_info.setdefault("errors", []).append(f"DeepSeek candidate review failed: {exc}")
        return selected[: review_return_count(args)]

    by_id = {str(item.get("aweme_id") or ""): item for item in selected}
    review_map = {}
    for value in report.get("items", []) or []:
        if not isinstance(value, dict):
            continue
        aweme_id = str(value.get("aweme_id") or "")
        if aweme_id:
            review_map[aweme_id] = value
    for aweme_id, review in review_map.items():
        item = by_id.get(aweme_id)
        if not item:
            continue
        item["deepseek_reviewed"] = True
        editor_score = float_or_zero(review.get("editor_score"))
        item["deepseek_editor_score"] = editor_score
        item["deepseek_comment_hook"] = normalize_space(str(review.get("comment_hook") or ""))[:80]
        item["deepseek_reason"] = normalize_space(str(review.get("reason") or ""))[:160]
        primary_celebrities = review.get("primary_celebrities")
        if isinstance(primary_celebrities, list):
            item["primary_celebrities"] = [
                normalize_space(str(entity))
                for entity in primary_celebrities
                if likely_person_entity(normalize_space(str(entity)))
            ][:8]
        verified = review.get("verified_entities")
        if isinstance(verified, list):
            item["verified_entities"] = [normalize_space(str(entity)) for entity in verified if normalize_space(str(entity))][:8]
        if bool(review.get("discard")):
            item["deepseek_discard"] = True
            item["quality_score"] = float(item.get("quality_score") or 0) - 80
        else:
            item["deepseek_discard"] = False
            item["quality_score"] = float(item.get("quality_score") or 0) + editor_score * 0.45
    run_info["deepseek_candidate_review"] = report
    accepted = [item for item in selected if not bool(item.get("deepseek_discard"))]
    run_info["deepseek_candidate_review_summary"] = {
        "reviewed_count": len(review_map),
        "accepted_count": len(accepted),
        "discarded_count": len(selected) - len(accepted),
    }
    return sorted(
        accepted,
        key=lambda item: (
            not bool(item.get("deepseek_discard")),
            bool(item.get("deepseek_reviewed")),
            int_or_zero(item.get("engagement_tier_rank")),
            float(item.get("quality_score") or 0),
            float(item.get("deepseek_editor_score") or 0),
            int_or_zero(item.get("like_count")),
        ),
        reverse=True,
    )[: review_return_count(args)]


def review_return_count(args: argparse.Namespace) -> int:
    return max(0, max(int(args.limit), int(args.limit) * max(1, int(args.download_candidate_multiplier))))


def download_target_count(args: argparse.Namespace) -> int:
    return max(1, int(args.limit)) + max(0, int(args.download_reserve_count))


def diversify_candidates(
    candidates: list[dict[str, Any]],
    *,
    max_per_celebrity: int,
    run_info: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    max_per_celebrity = max(1, int(max_per_celebrity))
    counts: dict[str, int] = {}
    accepted: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for item in candidates:
        celebrities = candidate_celebrity_entities(item)
        blocked = [name for name in celebrities if counts.get(name, 0) >= max_per_celebrity]
        if blocked:
            skipped.append(
                {
                    "aweme_id": str(item.get("aweme_id") or ""),
                    "title": str(item.get("title") or "")[:160],
                    "blocked_celebrities": blocked,
                }
            )
            continue
        item["primary_celebrities"] = celebrities
        accepted.append(item)
        for name in celebrities:
            counts[name] = counts.get(name, 0) + 1

    if run_info is not None:
        run_info["celebrity_diversity"] = {
            "max_videos_per_celebrity": max_per_celebrity,
            "accepted_count": len(accepted),
            "skipped_count": len(skipped),
            "celebrity_counts": counts,
            "skipped": skipped[:30],
        }
    return accepted


def candidate_celebrity_entities(item: dict[str, Any]) -> list[str]:
    result: list[str] = []
    primary_values = item.get("primary_celebrities")
    if isinstance(primary_values, list):
        result.extend(normalize_space(str(value)) for value in primary_values if likely_person_entity(str(value)))

    verified_values = item.get("verified_entities")
    if not result and isinstance(verified_values, list):
        result.extend(str(value) for value in verified_values if str(value) in CELEBRITY_ENTITIES)

    known_values = item.get("known_entities")
    if isinstance(known_values, list):
        result.extend(str(value) for value in known_values if str(value) in CELEBRITY_ENTITIES)

    text = candidate_text(item)
    result.extend(entity for entity in CELEBRITY_ENTITIES if entity in text)
    return dedupe_keep_order([value for value in result if value])


def likely_person_entity(value: str) -> bool:
    value = normalize_space(value)
    if value in CELEBRITY_ENTITIES:
        return True
    if value in NON_PERSON_ENTITIES or not re.fullmatch(r"[\u4e00-\u9fff]{2,4}", value):
        return False
    return not any(term in value for term in ("电影", "电视", "综艺", "剧集", "节目", "演唱会", "工作室"))


def candidate_text(item: dict[str, Any]) -> str:
    return normalize_space(
        " ".join(
            str(item.get(key) or "")
            for key in ("title", "author", "source_keyword", "aweme_id", "url")
        )
    )


def matched_known_entities(item: dict[str, Any], hot_terms: list[str]) -> list[str]:
    text = candidate_text(item)
    entities = [entity for entity in KNOWN_ENTITIES if entity in text]
    entities.extend(term for term in hot_terms if len(term) >= 2 and term in text)
    return dedupe_keep_order(entities)


def likely_face_explainer(item: dict[str, Any]) -> bool:
    text = candidate_editorial_text(item).lower()
    return any(term.lower() in text for term in EXPLAINER_TERMS)


def candidate_editorial_text(item: dict[str, Any]) -> str:
    """Distinguish broad distribution tags from claims about the clip itself.

    Keep the original title for source/model review. Only these exact generic
    tags are ignored by the commentary filter; narrator cues in the caption,
    author name and more specific tags still reject a candidate.
    """
    title = str(item.get("title") or "")
    title = re.sub(r"#(?:娱乐八卦|内娱八卦)(?=$|[\s#，。！？,.!?])", " ", title)
    return normalize_space(f"{title} {item.get('author') or ''}")


def likely_star_clip(item: dict[str, Any]) -> bool:
    text = candidate_text(item)
    return any(term in text for term in STAR_CLIP_CUES)


def candidate_identity(item: dict[str, Any]) -> set[str]:
    content_id = str(item.get("content_id") or item.get("aweme_id") or "").strip()
    platform = str(item.get("platform") or "douyin").strip()
    values = {
        content_id,
        f"{platform}:{content_id}" if content_id else "",
        str(item.get("url") or "").strip(),
    }
    return {value for value in values if value}


def resolve_publish_time_filter(recent_hours: int) -> str:
    if recent_hours <= 0:
        return "0"
    if recent_hours <= 24:
        return "1"
    if recent_hours <= 24 * 7:
        return "7"
    if recent_hours <= 24 * 180:
        return "180"
    return "0"


def resolve_duration_filter(args: argparse.Namespace) -> str:
    value = normalize_space(str(args.tikhub_filter_duration or "auto"))
    if value != "auto":
        return value
    return "0"


def load_processed_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return set()
    values: set[str] = set()
    if isinstance(data, dict):
        for item in data.get("items", []):
            if isinstance(item, dict):
                values.update(candidate_identity(item))
        for value in data.get("aweme_ids", []):
            values.add(str(value))
    elif isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                values.update(candidate_identity(item))
            else:
                values.add(str(item))
    return {value for value in values if value}


def update_processed_manifest(
    path: Path,
    selected: list[dict[str, Any]],
    args: argparse.Namespace,
    run_info: dict[str, Any],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[str, dict[str, Any]] = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            data = {}
        for item in data.get("items", []) if isinstance(data, dict) else []:
            if isinstance(item, dict):
                aweme_id = str(item.get("aweme_id") or "")
                if aweme_id:
                    existing[aweme_id] = item
    selected_at = dt.datetime.now(dt.timezone.utc).isoformat()
    for item in selected:
        aweme_id = str(item.get("aweme_id") or "")
        if not aweme_id:
            continue
        existing[aweme_id] = {
            "aweme_id": aweme_id,
            "content_id": item.get("content_id", aweme_id),
            "platform": item.get("platform", "douyin"),
            "url": item.get("url", ""),
            "title": item.get("title", ""),
            "author": item.get("author", ""),
            "like_count": item.get("like_count", 0),
            "comment_count": item.get("comment_count", 0),
            "share_count": item.get("share_count", 0),
            "duration_ms": item.get("duration_ms", 0),
            "create_time_iso": item.get("create_time_iso", ""),
            "known_entities": item.get("known_entities", []),
            "verified_entities": item.get("verified_entities", []),
            "primary_celebrities": item.get("primary_celebrities", []),
            "quality_score": item.get("quality_score", 0),
            "output_date": args.output_date,
            "selected_at": selected_at,
        }
    payload = {
        "updated_at": selected_at,
        "count": len(existing),
        "items": sorted(existing.values(), key=lambda value: str(value.get("selected_at", "")), reverse=True),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    run_info["processed_manifest_updated"] = {"path": str(path), "count": len(existing)}


def download_selected(
    args: argparse.Namespace,
    selected: list[dict[str, Any]],
    downloads_dir: Path,
    selected_dir: Path,
    run_info: dict[str, Any],
) -> set[str]:
    downloaded: set[str] = set()
    stats: list[dict[str, Any]] = []
    run_info["tikhub_download"] = stats
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36"
        ),
        "Referer": "https://www.douyin.com/",
        "Accept": "*/*",
    }
    timeout = httpx.Timeout(connect=20, read=60, write=60, pool=20)
    target_count = download_target_count(args)
    with httpx.Client(headers=headers, timeout=timeout, follow_redirects=True) as client:
        for idx, item in enumerate(selected, 1):
            if count_selected_files(selected_dir) >= target_count:
                break
            aweme_id = str(item.get("aweme_id") or f"rank{idx}")
            platform = str(item.get("platform") or "douyin")
            rejection = candidate_media_rejection_reason(item)
            if rejection:
                stats.append({"aweme_id": aweme_id, "platform": platform, "status": "skipped", "error": rejection})
                continue
            file_id = safe_file_id(aweme_id)
            urls = [
                url for url in item.get("download_urls") or []
                if isinstance(url, str) and url.startswith(("http://", "https://"))
                and not explicit_nonvideo_url_kind(url)
            ]
            urls = urls[: max(1, args.download_max_urls)]
            for url_idx, url in enumerate(urls, 1):
                target = downloads_dir / f"{idx:02d}_{platform}_{file_id}.mp4"
                temp_target = target.with_suffix(".mp4.part")
                started = time.monotonic()
                bytes_written = 0
                try:
                    referer = "https://www.kuaishou.com/" if platform == "kuaishou" else "https://www.douyin.com/"
                    with client.stream("GET", url, headers={"Referer": referer}) as response:
                        response.raise_for_status()
                        with temp_target.open("wb") as handle:
                            for chunk in response.iter_bytes():
                                if not chunk:
                                    continue
                                if time.monotonic() - started > args.download_timeout_seconds:
                                    raise TimeoutError("TikHub CDN download timed out")
                                handle.write(chunk)
                                bytes_written += len(chunk)
                    if bytes_written <= 0:
                        raise ValueError("downloaded empty file")
                    media_validation = validate_downloaded_video(temp_target)
                    temp_target.replace(target)
                    selected_dir.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, selected_dir / target.name)
                    downloaded.add(aweme_id)
                    stats.append(
                        {
                            "aweme_id": aweme_id,
                            "platform": platform,
                            "status": "downloaded",
                            "method": "direct_url",
                            "url_index": url_idx,
                            "bytes": bytes_written,
                            "path": str(target),
                            "media_validation": media_validation,
                        }
                    )
                    break
                except Exception as exc:  # noqa: BLE001
                    if temp_target.exists():
                        temp_target.unlink()
                    stats.append(
                        {
                            "aweme_id": aweme_id,
                            "platform": platform,
                            "status": "failed",
                            "method": "direct_url",
                            "url_index": url_idx,
                            "error": str(exc),
                        }
                    )
            if aweme_id not in downloaded and str(item.get("url") or "").startswith(("http://", "https://")):
                target = downloads_dir / f"{idx:02d}_{platform}_{file_id}.mp4"
                page_result = download_page_video(
                    str(item.get("url")),
                    target,
                    timeout_seconds=max(30, int(args.yt_dlp_timeout_seconds)),
                )
                page_result.update({"aweme_id": aweme_id, "platform": platform, "method": "yt_dlp"})
                stats.append(page_result)
                if page_result.get("status") == "downloaded":
                    selected_dir.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, selected_dir / target.name)
                    downloaded.add(aweme_id)
            if aweme_id not in downloaded:
                run_info["errors"].append(f"TikHub download failed aweme_id={aweme_id}")
    return downloaded


def validate_downloaded_video(path: Path) -> dict[str, Any]:
    """Require a real video stream and one decoded frame before admitting a clip."""
    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
            check=False, capture_output=True, text=True,
            timeout=MEDIA_VALIDATION_TIMEOUT_SECONDS,
        )
        if probe.returncode != 0:
            raise ValueError(f"video probe failed: {normalize_space(probe.stderr)[:400]}")
        metadata = json.loads(probe.stdout)
        streams = [
            stream for stream in metadata.get("streams", [])
            if stream.get("codec_type") == "video"
            and not int_or_zero((stream.get("disposition") or {}).get("attached_pic"))
            and int_or_zero(stream.get("width")) > 0 and int_or_zero(stream.get("height")) > 0
        ]
        if not streams:
            raise ValueError("download has no video stream (audio/image-only or invalid payload)")
        stream = streams[0]
        durations = []
        for value in (stream.get("duration"), (metadata.get("format") or {}).get("duration")):
            try:
                duration = float(value)
            except (TypeError, ValueError):
                continue
            if math.isfinite(duration) and duration > 0:
                durations.append(duration)
        if not durations:
            raise ValueError("download has no positive video duration")
        decoded = subprocess.run(
            [
                "ffmpeg", "-v", "error", "-nostdin", "-xerror", "-threads", "1",
                "-i", str(path), "-map", f"0:{int_or_zero(stream.get('index'))}",
                "-an", "-sn", "-dn", "-frames:v", "1", "-f", "framehash", "-",
            ],
            check=False, capture_output=True, text=True,
            timeout=MEDIA_VALIDATION_TIMEOUT_SECONDS,
        )
        decoded_frames = [line for line in decoded.stdout.splitlines() if line.strip() and not line.startswith("#")]
        if decoded.returncode != 0 or not decoded_frames:
            raise ValueError(f"video frame decode failed: {normalize_space(decoded.stderr)[:400]}")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        raise ValueError(f"video validation failed: {normalize_space(str(exc))[:400]}") from exc
    return {
        "video_stream_index": int_or_zero(stream.get("index")),
        "width": int_or_zero(stream.get("width")),
        "height": int_or_zero(stream.get("height")),
        "duration_seconds": max(durations),
        "decoded_frames": len(decoded_frames),
    }


def download_page_video(url: str, target: Path, *, timeout_seconds: int) -> dict[str, Any]:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    command = [
        sys.executable,
        "-m",
        "yt_dlp",
        "--no-playlist",
        "--no-progress",
        "--no-warnings",
        "--retries",
        "3",
        "--fragment-retries",
        "3",
        "--socket-timeout",
        "30",
        "--merge-output-format",
        "mp4",
        "--format",
        "bv*+ba/b",
        "--output",
        str(target),
        url,
    ]
    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=max(30, timeout_seconds),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        cleanup_download_parts(target)
        return {"status": "failed", "error": normalize_space(str(exc))[:500]}
    if completed.returncode != 0 or not target.exists() or target.stat().st_size <= 0:
        error = normalize_space(completed.stderr or completed.stdout or f"yt-dlp exit {completed.returncode}")
        cleanup_download_parts(target)
        return {"status": "failed", "error": error[:500]}
    try:
        media_validation = validate_downloaded_video(target)
    except ValueError as exc:
        cleanup_download_parts(target)
        return {"status": "failed", "error": str(exc)}
    return {
        "status": "downloaded", "bytes": target.stat().st_size, "path": str(target),
        "media_validation": media_validation,
    }


def cleanup_download_parts(target: Path) -> None:
    for path in target.parent.glob(f"{target.name}*"):
        if path.is_file():
            path.unlink()


def safe_file_id(value: str) -> str:
    cleaned = re.sub(r"[^0-9A-Za-z_.-]+", "_", str(value or "")).strip("_.")
    return cleaned[:80] or "video"


def write_reports(
    reports_dir: Path,
    keywords: list[str],
    candidates: list[dict[str, Any]],
    selected: list[dict[str, Any]],
    run_info: dict[str, Any],
) -> None:
    reports_dir.mkdir(parents=True, exist_ok=True)
    write_json(reports_dir / "keywords.json", keywords)
    write_json(reports_dir / "candidates.json", candidates)
    write_json(reports_dir / "selected.json", selected)
    write_json(reports_dir / "run_info.json", run_info)
    with (reports_dir / "selected.csv").open("w", encoding="utf-8", newline="") as handle:
        fieldnames = [
            "rank",
            "platform",
            "aweme_id",
            "like_count",
            "comment_count",
            "share_count",
            "play_count",
            "duration_ms",
            "engagement_tier",
            "engagement_signal",
            "age_hours",
            "freshness_score",
            "quality_score",
            "known_entities",
            "verified_entities",
            "primary_celebrities",
            "hot_context_matches",
            "commentability_terms",
            "clip_type",
            "deepseek_editor_score",
            "deepseek_comment_hook",
            "create_time_iso",
            "author",
            "source_keyword",
            "title",
            "url",
        ]
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for idx, item in enumerate(selected, 1):
            row = {key: item.get(key, "") for key in fieldnames}
            row["rank"] = idx
            for key in (
                "known_entities",
                "verified_entities",
                "primary_celebrities",
                "hot_context_matches",
                "commentability_terms",
            ):
                if isinstance(row.get(key), list):
                    row[key] = "|".join(str(value) for value in row[key])
            writer.writerow(row)
    with (reports_dir / "summary.md").open("w", encoding="utf-8") as handle:
        handle.write("# TikHub Entertainment Daily\n\n")
        handle.write(f"- Keywords: {', '.join(keywords)}\n")
        handle.write(f"- Candidates: {len(candidates)}\n")
        handle.write(f"- Selected: {len(selected)}\n")
        selected_files = run_info.get("selected_files")
        if isinstance(selected_files, list):
            handle.write(f"- Selected files: {len(selected_files)}\n")
        handle.write("\n")
        for idx, item in enumerate(selected, 1):
            handle.write(
                f"{idx}. {item.get('title') or item.get('aweme_id')} "
                f"platform={item.get('platform', 'douyin')} "
                f"likes={item.get('like_count')} comments={item.get('comment_count')} "
                f"plays={item.get('play_count')} tier={item.get('engagement_tier', '')} "
                f"score={item.get('quality_score')} duration={duration_seconds(item)}s "
                f"type={item.get('clip_type', '')} keyword={item.get('source_keyword')}\n"
                f"   {item.get('url')}\n"
            )


def record_selected_files(selected_dir: Path, run_info: dict[str, Any]) -> None:
    files = []
    for path in sorted(selected_dir.glob("*")):
        if path.is_file():
            files.append({"name": path.name, "bytes": path.stat().st_size})
    run_info["selected_files"] = files


def count_selected_files(selected_dir: Path) -> int:
    return sum(1 for path in selected_dir.glob("*") if path.is_file())


def selected_aweme_ids(selected_dir: Path) -> set[str]:
    ids: set[str] = set()
    for path in selected_dir.glob("*"):
        if not path.is_file():
            continue
        match = re.search(r"(\d{15,})", path.name)
        if match:
            ids.add(match.group(1))
    return ids


def rewrite_selected_dir(selected_dir: Path, selected: list[dict[str, Any]]) -> None:
    temp_dir = selected_dir / "_final"
    if temp_dir.exists():
        shutil.rmtree(temp_dir)
    temp_dir.mkdir(parents=True, exist_ok=True)
    for idx, item in enumerate(selected, 1):
        aweme_id = str(item.get("aweme_id") or "")
        platform = str(item.get("platform") or "douyin")
        file_id = safe_file_id(aweme_id)
        matches = [
            path
            for path in selected_dir.glob("*")
            if path.is_file() and (not aweme_id or file_id in path.name)
        ]
        if not matches:
            continue
        source = matches[0]
        shutil.copy2(source, temp_dir / f"{idx:02d}_{platform}_{file_id or source.stem}{source.suffix}")
    for path in selected_dir.glob("*"):
        if path.is_file():
            path.unlink()
    for path in temp_dir.glob("*"):
        shutil.move(str(path), selected_dir / path.name)
    temp_dir.rmdir()


def first_dict(*values: Any) -> dict[str, Any]:
    for value in values:
        if isinstance(value, dict):
            return value
    return {}


def nested_get(value: dict[str, Any], keys: list[str]) -> Any:
    current: Any = value
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def find_first_value(data: Any, keys: set[str]) -> Any:
    if isinstance(data, dict):
        for key in keys:
            if key in data and data[key] not in (None, ""):
                return data[key]
        for value in data.values():
            found = find_first_value(value, keys)
            if found not in (None, ""):
                return found
    elif isinstance(data, list):
        for value in data:
            found = find_first_value(value, keys)
            if found not in (None, ""):
                return found
    return None


def matches_any_term(item: dict[str, Any], terms: list[str]) -> bool:
    text = " ".join(str(item.get(key) or "") for key in ("title", "author"))
    return any(term in text for term in terms)


def split_terms(raw: str) -> list[str]:
    return [part.strip() for part in str(raw or "").split(",") if part.strip()]


def safe_slug(value: str) -> str:
    slug = re.sub(r"[^0-9A-Za-z_.\-\u4e00-\u9fff]+", "_", value).strip("_")
    return slug[:40] or "keyword"


def normalize_space(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def duration_seconds(item: dict[str, Any]) -> int:
    return int_or_zero(item.get("duration_ms")) // 1000


def timestamp_iso(value: int) -> str:
    if not value:
        return ""
    try:
        return dt.datetime.fromtimestamp(value, dt.timezone.utc).isoformat()
    except (OSError, OverflowError, ValueError):
        return ""


def int_or_zero(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def float_or_zero(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def dedupe_keep_order(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        key = value.strip()
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(key)
    return result


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def project_path(value: str | Path) -> Path:
    path = Path(value).expanduser()
    if path.is_absolute():
        return path
    return ROOT / path


if __name__ == "__main__":
    raise SystemExit(main())
