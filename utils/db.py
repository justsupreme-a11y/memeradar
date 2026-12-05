import os
import hashlib
import logging
from datetime import datetime, timezone
from supabase import create_client, Client

log = logging.getLogger(__name__)

SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "")

_client: Client | None = None


def get_client() -> Client:
    global _client
    if _client is None:
        _client = create_client(SUPABASE_URL, SUPABASE_KEY)
    return _client


def make_hash(title: str, source: str) -> str:
    raw = f"{source}:{title.strip().lower()}"
    return hashlib.md5(raw.encode()).hexdigest()


def save_meme(
    title: str,
    url: str,
    source: str,
    platform: str,
    image_url: str = "",
    view_count: int = 0,
    like_count: int = 0,
    comment_count: int = 0,
    category: str = "general",
    related_links: list = [],
    extra: dict = {},
    skip_filter: bool = False,  # 큐레이션 소스는 필터 스킵
) -> bool:
    # 밈 필터 적용
    if not skip_filter:
        try:
            from utils.meme_filter import is_meme_worthy
            if not is_meme_worthy(title, source):
                return False
        except Exception as e:
            log.debug(f"필터 오류 (무시): {e}")

    db = get_client()
    content_hash = make_hash(title, source)

    try:
        existing = db.table("memes").select("id").eq("content_hash", content_hash).execute()
        if existing.data:
            return False
    except Exception:
        return False

    try:
        db.table("memes").insert({
            "title":         title,
            "url":           url,
            "source":        source,
            "platform":      platform,
            "image_url":     image_url,
            "view_count":    view_count,
            "like_count":    like_count,
            "comment_count": comment_count,
            "category":      category,
            "related_links": related_links,
            "content_hash":  content_hash,
            "extra":         extra,
            "collected_at":  datetime.now(timezone.utc).isoformat(),
        }).execute()
        return True
    except Exception as e:
        log.error(f"DB 저장 실패: {e}")
        return False


def refresh_by_url(url: str, title: str, source: str, image_url: str) -> bool:
    """같은 URL이 이미 있으면 제목·썸네일을 갱신하고 True. 없으면 False."""
    try:
        db = get_client()
        rows = db.table("memes").select("id").eq("url", url).eq("source", source).execute().data
        if not rows:
            return False
        for i, row in enumerate(rows):
            data = {"title": title}
            if image_url:
                data["image_url"] = image_url
            if i == 0:
                data["content_hash"] = make_hash(title, source)
            db.table("memes").update(data).eq("id", row["id"]).execute()
        log.info(f"갱신 {len(rows)}건: {title}")
        return True
    except Exception as e:
        log.error(f"DB 갱신 실패: {e}")
        return True  # 확인 실패 시 중복 저장 방지
