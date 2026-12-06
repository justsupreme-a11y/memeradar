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
    dedupe_by_url: bool = False,  # 소스+URL이 같으면 제목이 달라도 중복으로 간주 (게시글 URL이 고유한 소스 전용)
    filter_text: str | None = None,  # 밈 필터 판정에 쓸 텍스트(예: 제목+미리보기). 없으면 제목만 사용
) -> bool:
    # 밈 필터 적용
    if not skip_filter:
        try:
            from utils.meme_filter import is_meme_worthy
            if not is_meme_worthy(filter_text or title, source):
                return False
        except Exception as e:
            log.debug(f"필터 오류 (무시): {e}")

    db = get_client()
    content_hash = make_hash(title, source)

    try:
        existing = db.table("memes").select("id").eq("content_hash", content_hash).execute()
        if existing.data:
            return False
        # 제목에 댓글수·조회수 등 변하는 값이 섞이거나 작성자가 제목을 고치면 해시가 달라져
        # 같은 글이 중복 저장됨 → URL이 고유한 소스는 소스+URL로 한 번 더 확인
        if dedupe_by_url and url:
            same_url = db.table("memes").select("id").eq("url", url).eq("source", source).limit(1).execute()
            if same_url.data:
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
    """같은 URL이 이미 있으면 제목·썸네일을 갱신하고 True. 없으면 False.
    값이 달라진 행만 갱신(매 수집마다 불필요한 UPDATE 방지)."""
    try:
        db = get_client()
        rows = (
            db.table("memes")
            .select("id,title,image_url,content_hash")
            .eq("url", url).eq("source", source)
            .execute().data
        )
        if not rows:
            return False
        new_hash = make_hash(title, source)
        changed = 0
        for i, row in enumerate(rows):
            data = {}
            if row.get("title") != title:
                data["title"] = title
            if image_url and row.get("image_url") != image_url:
                data["image_url"] = image_url
            if i == 0 and row.get("content_hash") != new_hash:
                # 같은 제목의 다른 행이 이미 그 해시를 갖고 있으면(과거 중복 행) 유니크 제약 충돌 → 해시는 건드리지 않음
                clash = db.table("memes").select("id").eq("content_hash", new_hash).limit(1).execute().data
                if not clash:
                    data["content_hash"] = new_hash
            if data:
                db.table("memes").update(data).eq("id", row["id"]).execute()
                changed += 1
        if changed:
            log.info(f"갱신 {changed}/{len(rows)}건: {title}")
        return True
    except Exception as e:
        log.error(f"DB 갱신 실패: {e}")
        return True  # 확인 실패 시 중복 저장 방지
