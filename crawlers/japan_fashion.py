"""
일본 패션·라이프스타일 매거진 RSS 수집기
- POPEYE / BRUTUS / WWDJAPAN

수집 범위:
- RSS의 제목·원문 링크·발행일 + 원문 대표 이미지 URL(핫링크, 이미지 파일은 저장하지 않음)
- 제목은 Claude API로 한국어 번역해 title에 저장, 일본어 원문은 extra.title_ja에 보관
  · ANTHROPIC_API_KEY가 없거나 번역 실패 시 일본어 원문 제목으로 저장하고 다음 실행에서 재시도
- 본문(content:encoded)·요약(description)은 저장하지 않음
- 2026-12-08 사용자 결정: 비수익 운영 전제로 대표 이미지 핫링크·제목 번역 적용
  (WWDJAPAN '著作権について'는 이미지 직접 링크 금지 조항 있음 — 리스크 인지 후 결정)
- robots.txt 확인(2026-12-08): 세 곳 모두 /feed·기사 경로 차단 없음

제외한 후보와 사유는 main.py CRAWLERS 하단 주석 참고.
"""

import os
import json
import time
import random
import logging
from email.utils import parsedate_to_datetime

import requests
from bs4 import BeautifulSoup
from utils.db import save_meme, get_client

logging.basicConfig(level=logging.INFO, format="%(asctime)s [japan_fashion] %(message)s")
log = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; memeradar-rss/1.0)",
    "Accept-Language": "ja,ko;q=0.8",
}

FEEDS = [
    {"name": "POPEYE",   "source": "popeye",   "url": "https://popeyemagazine.jp/feed/"},
    {"name": "BRUTUS",   "source": "brutus",   "url": "https://brutus.jp/feed/"},
    {"name": "WWDJAPAN", "source": "wwdjapan", "url": "https://www.wwdjapan.com/feed"},
]

MAX_ITEMS = 20

# ── 번역 ──────────────────────────────────────────────────
# anthropic SDK(httpx2·anyio>=4)가 supabase 1.2.0의 httpx==0.24.1(anyio 3)과 충돌 → requests로 Messages API 직접 호출
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
TRANSLATE_MODEL = "claude-opus-5-5"

TRANSLATE_PROMPT = """아래는 일본 패션·라이프스타일 매거진 기사 제목 목록이다.
각 제목을 자연스러운 한국어 기사 제목으로 번역하라.
- 브랜드명·인명·작품명은 한국에서 통용되는 표기를 쓰고, 통용 표기가 없으면 원문 알파벳/가타카나 발음대로 쓴다
- 의역은 최소화하고 원문에 없는 내용을 덧붙이지 않는다
- 입력과 같은 순서·같은 개수로 반환한다

제목 목록(JSON 배열):
{titles}"""


def translate_titles(titles: list[str]) -> list[str] | None:
    """일본어 제목 → 한국어. 키가 없거나 실패하면 None."""
    key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not key or not titles:
        return None
    body = {
        "model": TRANSLATE_MODEL,
        "max_tokens": 16000,
        "output_config": {
            "effort": "low",
            "format": {
                "type": "json_schema",
                "schema": {
                    "type": "object",
                    "properties": {"titles": {"type": "array", "items": {"type": "string"}}},
                    "required": ["titles"],
                    "additionalProperties": False,
                },
            },
        },
        "messages": [{"role": "user", "content": TRANSLATE_PROMPT.format(
            titles=json.dumps(titles, ensure_ascii=False))}],
    }
    headers = {
        "x-api-key": key,
        "anthropic-version": "2026-10-21",
        "content-type": "application/json",
    }
    for attempt in range(3):
        try:
            resp = requests.post(ANTHROPIC_URL, headers=headers, json=body, timeout=120)
            if resp.status_code in (429, 500, 502, 503, 504, 529):
                time.sleep(5 * (attempt + 1))
                continue
            resp.raise_for_status()
            data = resp.json()
            if data.get("stop_reason") != "end_turn":
                log.warning(f"번역 중단: stop_reason={data.get('stop_reason')}")
                return None
            text = next(b["text"] for b in data["content"] if b.get("type") == "text")
            out = json.loads(text)["titles"]
            if len(out) != len(titles):
                log.warning(f"번역 개수 불일치 {len(out)}/{len(titles)} — 원문 유지")
                return None
            return [o.strip() or t for o, t in zip(out, titles)]
        except Exception as e:
            log.warning(f"번역 실패: {e}")
            return None
    return None


# ── 이미지 ────────────────────────────────────────────────
def _rss_image(it) -> str:
    """RSS 항목에서 대표 이미지 URL: media:thumbnail → media:content → enclosure → 본문 첫 img."""
    for tag in ("media:thumbnail", "media:content", "thumbnail", "content"):
        el = it.find(tag, attrs={"url": True})
        if el and el["url"].startswith("http"):
            return el["url"]
    enc = it.find("enclosure", attrs={"url": True})
    if enc and enc.get("type", "").startswith("image") and enc["url"].startswith("http"):
        return enc["url"]
    enc_el = it.find("content:encoded") or it.find("encoded")
    if enc_el:
        img = BeautifulSoup(enc_el.get_text(), "html.parser").find("img", src=True)
        if img and img["src"].startswith("http"):
            return img["src"]
    return ""


def _og_image(url: str) -> str:
    """기사 페이지의 og:image (RSS에 이미지가 없을 때만, 신규·미보완 항목에 한해 1회 요청)."""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        meta = soup.find("meta", property="og:image") or soup.find("meta", attrs={"name": "twitter:image"})
        src = (meta.get("content") or "").strip() if meta else ""
        return src if src.startswith("http") else ""
    except Exception as e:
        log.debug(f"og:image 실패 {url}: {e}")
        return ""


# ── 수집 ──────────────────────────────────────────────────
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
        title = it.title.get_text(strip=True) if it.title else ""
        link  = it.link.get_text(strip=True) if it.link else ""
        if not title or not link.startswith("http"):
            continue
        pub = it.pubDate.get_text(strip=True) if it.pubDate else ""
        items.append({
            "title_ja": title, "url": link,
            "published_at": _iso(pub), "image_url": _rss_image(it),
        })
    return items


def _existing(source: str, urls: list[str]) -> dict:
    """이미 저장된 행: url → {id, image_url, extra}"""
    if not urls:
        return {}
    rows = (
        get_client().table("memes")
        .select("id,url,image_url,extra")
        .eq("source", source).in_("url", urls)
        .execute().data
    )
    return {r["url"]: r for r in rows}


def run():
    total_new = 0
    total_upd = 0
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY"))
    if not has_key:
        log.warning("ANTHROPIC_API_KEY 없음 — 제목 번역 없이 원문 저장")

    for feed in FEEDS:
        log.info(f"수집: {feed['name']}")
        try:
            items = fetch_feed(feed)
            existing = _existing(feed["source"], [i["url"] for i in items])
        except Exception as e:
            log.warning(f"{feed['name']} 실패: {e}")
            continue
        log.info(f"  → {len(items)}건 (기존 {len(existing)}건)")

        # 신규 항목 + 번역·이미지가 빠진 기존 항목만 처리
        todo = []
        for item in items:
            row = existing.get(item["url"])
            extra = (row or {}).get("extra") or {}
            if row and row.get("image_url") and (extra.get("title_ko") or not has_key):
                continue
            item["row"] = row
            todo.append(item)
        if not todo:
            continue

        need_tr = [i for i in todo if not ((i["row"] or {}).get("extra") or {}).get("title_ko")]
        ko = translate_titles([i["title_ja"] for i in need_tr]) or []
        for i, t in zip(need_tr, ko):
            i["title_ko"] = t

        for item in todo:
            row = item["row"]
            if not item["image_url"] and not (row or {}).get("image_url"):
                item["image_url"] = _og_image(item["url"])
                time.sleep(random.uniform(0.5, 1.0))

            title_ko = item.get("title_ko") or ((row or {}).get("extra") or {}).get("title_ko")
            extra = {
                **((row or {}).get("extra") or {}),
                "magazine":     feed["name"],
                "lang":         "ja",
                "title_ja":     item["title_ja"],
                "published_at": item["published_at"],
            }
            if title_ko:
                extra["title_ko"] = title_ko
            title = title_ko or item["title_ja"]

            if row:
                data = {"title": title, "extra": extra}
                if item["image_url"]:
                    data["image_url"] = item["image_url"]
                try:
                    get_client().table("memes").update(data).eq("id", row["id"]).execute()
                    total_upd += 1
                except Exception as e:
                    log.warning(f"갱신 실패 {item['url']}: {e}")
                continue

            if save_meme(
                title=title, url=item["url"],
                source=feed["source"], platform="global",
                image_url=item["image_url"], category="fashion",
                extra=extra, dedupe_by_url=True,
            ):
                total_new += 1

        time.sleep(random.uniform(1.0, 2.0))

    log.info(f"일본 매거진 완료 — 신규 {total_new}건, 번역·이미지 보완 {total_upd}건")
    return total_new


if __name__ == "__main__":
    run()
