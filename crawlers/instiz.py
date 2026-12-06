"""
인스티즈 크롤러 v3
- instiz.net/hot.htm — HOT 인기글
- 제목은 h3.search_title / span.post_title만 사용(게시판명·댓글수·조회수 분리), 중복 방지: 소스+URL 기준
- 공지/이벤트 제외
- 조회수 필터링
"""

import re
import time
import random
import logging
import requests
from bs4 import BeautifulSoup
from utils.db import save_meme, refresh_by_url
from utils.category import classify_category

logging.basicConfig(level=logging.INFO, format="%(asctime)s [instiz] %(message)s")
log = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept-Language": "ko-KR,ko;q=0.9",
    "Referer": "https://www.instiz.net/",
}

BASE_URL = "https://www.instiz.net"

BOARDS = [
    {"url": f"{BASE_URL}/hot.htm",        "name": "HOT 인기글"},
    {"url": f"{BASE_URL}/hot.htm?type=2", "name": "연예 인기글"},
    {"url": f"{BASE_URL}/hot.htm?type=1", "name": "이슈 인기글"},
]

SKIP_KEYWORDS = [
    "공지", "notice", "안내", "이벤트", "광고", "운영",
    "신고", "규정", "공고", "모집", "투표", "[공지]", "[안내]",
]

MIN_VIEWS = 500


def is_skip(title: str) -> bool:
    t = title.lower()
    return any(kw in t for kw in SKIP_KEYWORDS)


def normalize_url(href: str) -> str:
    """URL 정규화 — 중복 방지용"""
    if href.startswith("http"):
        return href.split("?")[0]  # 쿼리스트링 제거
    return (BASE_URL + href).split("?")[0]


def _num(text: str, label: str) -> int:
    """'조회 22119' / '좋아요 6' 형태에서 숫자 추출. 없으면 0."""
    m = re.search(rf"{label}\s*([\d,]+)", text or "")
    return int(m.group(1).replace(",", "")) if m else 0


def _thumb(a) -> str:
    """lazy 이미지: src는 blank.gif 플레이스홀더, 실제 주소는 data-original."""
    img = a.select_one(".thumb img")
    if img is None:
        return ""
    for attr in ("data-original", "src"):
        v = (img.get(attr) or "").strip()
        if v and "blank.gif" not in v and not v.startswith("data:"):
            return v
    return ""


def fetch_board(url: str, name: str) -> list[dict]:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")

        posts = []
        seen  = set()

        # 인스티즈 HOT 페이지: 게시글 카드는 <a href=".../pt/N"> 안에
        #   .minitext2(게시판) / h3.search_title(제목) / .cmt2(댓글수) / .search_content(시각·조회·좋아요)
        # 로 분리되어 있음. a.text 전체를 제목으로 쓰면 게시판명·댓글수·조회수가 섞이고,
        # 숫자가 바뀔 때마다 content_hash가 달라져 같은 글이 중복 저장됨 → h3 제목만 사용.
        for a in soup.select("a[href*='/pt/']"):
            href  = a.get("href", "")
            # 카드형(h3.search_title)과 순위 리스트형(span.post_title) 두 레이아웃이 섞여 있음
            title_el = a.select_one("h3.search_title") or a.select_one("span.post_title")
            if not href or title_el is None:
                continue

            title = title_el.get_text(" ", strip=True)
            if len(title) < 3:
                continue
            if is_skip(title):
                continue

            norm = normalize_url(href)
            if norm in seen:
                continue
            seen.add(norm)

            url_full = BASE_URL + href if href.startswith("/") else href

            # 조회·좋아요는 .minitext3에만 있음(.minitext2 미리보기 문구와 섞이지 않게 분리). 리스트형은 값 없음 → 0
            meta_text  = " ".join(e.get_text(strip=True) for e in a.select(".minitext3"))
            view_count = _num(meta_text, "조회")
            like_count = _num(meta_text, "좋아요")

            cmt_el        = a.select_one(".cmt2") or a.select_one(".cmt")
            comment_count = int(cmt_el.get_text(strip=True)) if cmt_el and cmt_el.get_text(strip=True).isdigit() else 0
            section_el    = a.select_one(".minitext2") or a.select_one(".minitext")
            # 본문 미리보기(.search_content 안의 .minitext2): 저장 제목에는 넣지 않고 밈 필터 판정에만 사용
            preview_el    = a.select_one(".search_content .minitext2")

            if view_count > 0 and view_count < MIN_VIEWS:
                continue

            posts.append({
                "title":         title,
                "url":           url_full,
                "view_count":    view_count,
                "like_count":    like_count,
                "comment_count": comment_count,
                "section":       section_el.get_text(strip=True) if section_el else "",
                "preview":       preview_el.get_text(" ", strip=True) if preview_el else "",
                "image_url":     _thumb(a),
            })

        return posts

    except Exception as e:
        log.warning(f"인스티즈 {name} 실패: {e}")
        return []


def run():
    total_new  = 0
    global_seen = set()  # 보드 간 중복 방지

    for board in BOARDS:
        log.info(f"수집: {board['name']}")
        posts = fetch_board(board["url"], board["name"])

        # 보드 간 중복 제거
        unique = []
        for p in posts:
            norm = normalize_url(p["url"])
            if norm not in global_seen:
                global_seen.add(norm)
                unique.append(p)

        log.info(f"  → {len(unique)}건 (중복 제거 후)")

        for post in unique:
            # 이미 저장된 글이면(옛 형식의 지저분한 제목 포함) 제목·썸네일만 갱신하고 신규 저장은 건너뜀
            if refresh_by_url(post["url"], post["title"], "instiz", post["image_url"]):
                continue

            category = classify_category(post["title"])
            saved = save_meme(
                title=post["title"],
                url=post["url"],
                source="instiz",
                platform="domestic",
                image_url=post["image_url"],
                view_count=post["view_count"],
                like_count=post["like_count"],
                comment_count=post["comment_count"],
                category=category,
                extra={"board": board["name"], "section": post["section"]},
                dedupe_by_url=True,
                # 예전에는 미리보기까지 제목에 섞여 필터를 통과했음 → 같은 기준 유지(제목+미리보기로 판정)
                filter_text=f"{post['title']} {post['preview']}".strip(),
            )
            if saved:
                total_new += 1

        time.sleep(random.uniform(2.0, 4.0))

    log.info(f"인스티즈 완료 — 신규 {total_new}건")
    return total_new


if __name__ == "__main__":
    run()
