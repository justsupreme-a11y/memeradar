"""
일본 패션·라이프스타일 매거진 RSS 수집기
- POPEYE / BRUTUS / WWDJAPAN

수집 범위 (저작권 리스크 관리 — 2026-12-08 결정):
- RSS의 제목·원문 링크·발행일만 저장
- 본문(content:encoded)·요약(description)·이미지는 저장하지 않음 (번역 게재·핫링크 금지)
  · WWDJAPAN '著作権について': 画像等への直接リンク禁止, 無断転載禁止
- robots.txt 확인(2026-12-08): 세 곳 모두 /feed 수집 경로 차단 없음

제외한 후보와 사유는 main.py CRAWLERS 하단 주석 참고.
"""

import time
import random
import logging
from email.utils import parsedate_to_datetime

import requests
from bs4 import BeautifulSoup
from utils.db import save_meme

logging.basicConfig(level=logging.INFO, format="%(asctime)s [japan_fashion] %(message)s")
log = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; memeradar-rss/1.0)",
    "Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.8",
    "Accept-Language": "ja,ko;q=0.8",
}

FEEDS = [
    {"name": "POPEYE",   "source": "popeye",   "url": "https://popeyemagazine.jp/feed/"},
    {"name": "BRUTUS",   "source": "brutus",   "url": "https://brutus.jp/feed/"},
    {"name": "WWDJAPAN", "source": "wwdjapan", "url": "https://www.wwdjapan.com/feed"},
]

MAX_ITEMS = 20


def _iso(pub: str) -> str:
    try:
        return parsedate_to_datetime(pub).isoformat()
    except Exception:
        return ""


def fetch_feed(feed: dict) -> list[dict]:
    resp = requests.get(feed["url"], headers=HEADERS, timeout=15)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.content, "xml")

    items = []
    for it in soup.find_all("item")[:MAX_ITEMS]:
        title = (it.title.get_text(strip=True) if it.title else "")
        link  = (it.link.get_text(strip=True) if it.link else "")
        if not title or not link.startswith("http"):
            continue
        pub = it.pubDate.get_text(strip=True) if it.pubDate else ""
        items.append({"title": title, "url": link, "published_at": _iso(pub)})
    return items


def run():
    total_new = 0
    for feed in FEEDS:
        log.info(f"수집: {feed['name']}")
        try:
            items = fetch_feed(feed)
        except Exception as e:
            log.warning(f"{feed['name']} 실패: {e}")
            continue
        log.info(f"  → {len(items)}건")

        for item in items:
            saved = save_meme(
                title=item["title"], url=item["url"],
                source=feed["source"], platform="global",
                image_url="",          # 이미지 미저장·미핫링크
                category="fashion",
                extra={
                    "magazine":     feed["name"],
                    "lang":         "ja",
                    "published_at": item["published_at"],
                },
                dedupe_by_url=True,
            )
            if saved:
                total_new += 1

        time.sleep(random.uniform(1.0, 2.0))

    log.info(f"일본 매거진 완료 — 신규 {total_new}건")
    return total_new


if __name__ == "__main__":
    run()
