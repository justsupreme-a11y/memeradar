"""
패션 매거진 통합 크롤러 v2
- 실제 URL 재확인 버전
- 하입비스트KR / GQ코리아 / 코스모폴리탄 / 보그코리아 / 엘르코리아
"""

import time
import random
import logging
import requests
from bs4 import BeautifulSoup
from utils.db import save_meme, refresh_by_url
from utils.category import classify_category

logging.basicConfig(level=logging.INFO, format="%(asctime)s [fashion_mag] %(message)s")
log = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept-Language": "ko-KR,ko;q=0.9",
}

MAGAZINES = [
    {
        "name":     "하입비스트 KR",
        "source":   "hypebeast",
        "urls":     ["https://hypebeast.kr/", "https://hypebeast.kr/footwear"],
        "selectors":["a.post-title", "h1 a", "h2 a", "h3 a", ".archive__item-title a"],
        "base":     "https://hypebeast.kr",
        "platform": "domestic",
    },
    {
        "name":     "하입비스트 EN",
        "source":   "hypebeast_en",
        "urls":     ["https://hypebeast.com/", "https://hypebeast.com/fashion"],
        "selectors":["a.post-title", "h1 a", "h2 a", "h3 a"],
        "base":     "https://hypebeast.com",
        "platform": "global",
    },
    {
        "name":     "GQ 코리아",
        "source":   "gqkorea",
        "urls":     ["https://www.gqkorea.co.kr/style/", "https://www.gqkorea.co.kr/culture/"],
        "selectors":[".entry-title a", "h2 a", "h3 a", ".post-title a", "article a"],
        "title_sel":".s_tit",
        "base":     "https://www.gqkorea.co.kr",
        "platform": "domestic",
    },
    {
        "name":     "코스모폴리탄",
        "source":   "cosmopolitan",
        "urls":     ["https://www.cosmopolitan.co.kr/fashion/", "https://www.cosmopolitan.co.kr/beauty/"],
        # 2026-12 확인: 기사 카드는 .atcbox > a[href^="/article/"] > .txtbox > p.tit (기존 선택자는 전부 0건)
        "selectors":[".atcbox a[href*='/article/']"],
        "title_sel":".tit",
        "base":     "https://www.cosmopolitan.co.kr",
        "platform": "domestic",
    },
    {
        "name":     "보그 코리아",
        "source":   "vogue",
        "urls":     ["https://www.vogue.co.kr/fashion/", "https://www.vogue.co.kr/beauty/"],
        # 2026-12 확인: 기사 링크는 a[href^="/YYYY/MM/DD/"] 안에 h3가 들어 있음(h3 a 선택자는 0건)
        "selectors":["a[href^='/20']"],
        "title_sel":"h3",
        "base":     "https://www.vogue.co.kr",
        "platform": "domestic",
    },
    {
        "name":     "엘르 코리아",
        "source":   "elle",
        "urls":     ["https://www.elle.co.kr/fashion/", "https://www.elle.co.kr/beauty/"],
        # 2026-12 확인: 코스모폴리탄과 동일한 CMS 구조(.atcbox / p.tit)
        "selectors":[".atcbox a[href*='/article/']"],
        "title_sel":".tit",
        "base":     "https://www.elle.co.kr",
        "platform": "domestic",
    },
]


def fetch_magazine(mag: dict) -> list[dict]:
    items = []
    seen  = set()

    for url in mag["urls"]:
        try:
            headers = {**HEADERS, "Referer": mag["base"] + "/"}
            resp = requests.get(url, headers=headers, timeout=15)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")

            for sel in mag["selectors"]:
                for el in soup.select(sel):
                    href  = el.get("href", "")
                    if mag.get("title_sel"):
                        # 제목 태그만 사용(분류·날짜·기자명 제외). 제목 태그 없는 메뉴 링크는 제외
                        tit = el.select_one(mag["title_sel"])
                        title = tit.get_text(" ", strip=True) if tit else ""
                    else:
                        title = el.text.strip()
                    if not title or not href or href in seen:
                        continue
                    if len(title) < 5:
                        continue
                    if href in ("#", "/", mag["base"], mag["base"] + "/"):
                        continue
                    seen.add(href)

                    if not href.startswith("http"):
                        href = mag["base"] + href

                    # 링크 안의 이미지를 우선 사용 — 앞쪽 이미지를 집으면 이전 기사 썸네일이 붙음
                    img_el = el.find("img")
                    if img_el is None and not mag.get("title_sel"):
                        img_el = el.find_previous("img") or el.find_next("img")
                    image_url = ""
                    if img_el:
                        # 지연 로딩: src는 빈 자리표시자(data:), 실제 주소는 data-src
                        image_url = img_el.get("data-src") or img_el.get("src") or ""
                        if image_url.startswith("data:"):
                            image_url = ""
                        if image_url.startswith("//"):
                            image_url = "https:" + image_url
                        elif image_url.startswith("/"):
                            image_url = mag["base"] + image_url

                    items.append({"title": title, "url": href, "image_url": image_url})

            time.sleep(random.uniform(1.0, 2.0))

        except Exception as e:
            log.warning(f"{mag['name']} {url} 실패: {e}")

    return items[:25]


def run():
    total_new = 0

    for mag in MAGAZINES:
        log.info(f"수집: {mag['name']}")
        items = fetch_magazine(mag)
        log.info(f"  → {len(items)}건")

        for item in items:
            # 기존에 잘못 저장된 GQ 제목·썸네일 갱신 (갱신했으면 새로 저장하지 않음)
            if mag["source"] == "gqkorea" and refresh_by_url(
                    item["url"], item["title"], mag["source"], item["image_url"]):
                continue

            category = classify_category(item["title"])
            if category == "general":
                category = "fashion"

            saved = save_meme(
                title=item["title"], url=item["url"],
                source=mag["source"], platform=mag["platform"],
                image_url=item["image_url"], category=category,
                extra={"magazine": mag["name"]},
                dedupe_by_url=True,
            )
            if saved:
                total_new += 1

        time.sleep(random.uniform(2.0, 4.0))

    log.info(f"패션 매거진 완료 — 신규 {total_new}건")
    return total_new

if __name__ == "__main__":
    run()
