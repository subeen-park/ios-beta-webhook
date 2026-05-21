"""
beta_cache.json 초기 데이터 채우기
한 번만 실행하면 됩니다.
"""
import os
import re
import json
import time
import warnings
import requests
from datetime import datetime, timedelta
from google import genai
from google.genai import types

warnings.filterwarnings("ignore", message="Unverified HTTPS request")

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODEL   = "gemini-2.5-flash-lite"
CACHE_FILE     = "beta_cache.json"
SSL_VERIFY     = False

HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"}

# 채울 베타 목록 (실제 MacRumors URL 포함)
BETAS_TO_CACHE = [
    {"title": "iOS 26.5 beta 2", "date": "2026-04-13", "article_url": "https://www.macrumors.com/2026/04/13/apple-seeds-ios-26-5-beta-2/"},
    {"title": "iOS 26.5 beta 1", "date": "2026-03-31", "article_url": "https://www.macrumors.com/2026/03/30/everything-new-in-ios-26-5-beta-1/"},
    {"title": "iOS 26.4 beta 3", "date": "2026-03-10", "article_url": "https://www.macrumors.com/2026/03/10/apple-seeds-ios-26-4-beta-3/"},
    {"title": "iOS 26.4 beta 2", "date": "2026-02-23", "article_url": "https://www.macrumors.com/2026/02/23/apple-releases-ios-26-4-beta-2/"},
    {"title": "iOS 26.4 beta 1", "date": "2026-02-16", "article_url": "https://www.macrumors.com/2026/02/16/apple-seeds-first-ios-26-4-beta/"},
]

SOOP_FEATURES = """
- 라이브 스트리밍 시청 및 송출
- 별풍선 등 유료 아이템 인앱결제 (StoreKit)
- 채팅 및 실시간 인터랙션 (이모티콘, 채팅)
- VOD 다시보기 및 클립
- 알림 및 채널 구독 기능 (APNs)
- PIP (화면 속 화면) 재생 (AVKit)
- 화질 및 스트리밍 설정 (AVFoundation)
- 소셜 로그인 (Apple Sign In, 카카오, 구글)
- 다크모드 / 라이브 액티비티 / 위젯 지원
- 보이스챗 및 멀티뷰
- 개인정보 및 접근권한 (카메라, 마이크, 알림)
"""


def get_release_notes_url(version_title: str) -> str:
    match = re.search(r"(\d+\.\d+)", version_title)
    if match:
        ver = match.group(1).replace(".", "_")
        return f"https://developer.apple.com/documentation/ios-ipados-release-notes/ios-ipados-{ver}-release-notes"
    return "https://developer.apple.com/documentation/ios-ipados-release-notes"


def fetch_article_content(url: str) -> str:
    try:
        res = requests.get(url, timeout=10, headers=HEADERS, verify=SSL_VERIFY)
        res.raise_for_status()
        text = res.text
        article_match = re.search(r'<article[^>]*>([\s\S]*?)</article>', text)
        if article_match:
            text = article_match.group(1)
        text = re.sub(r'<script[\s\S]*?</script>', '', text)
        text = re.sub(r'<style[\s\S]*?</style>', '', text)
        text = re.sub(r'<[^>]+>', ' ', text)
        text = re.sub(r'\s+', ' ', text).strip()
        return text[:5000] if len(text) > 200 else ""
    except Exception as e:
        print(f"    크롤링 오류: {e}")
        return ""


def generate_with_retry(client, model, system, prompt, max_retries=5) -> str:
    for attempt in range(max_retries):
        try:
            response = client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(system_instruction=system)
            )
            return response.text.strip()
        except Exception as e:
            err = str(e)
            if "429" in err or "RESOURCE_EXHAUSTED" in err:
                # retry 초 파싱
                wait_match = re.search(r"retry in (\d+)", err)
                wait = int(wait_match.group(1)) + 5 if wait_match else 60
                print(f"\n    한도 초과. {wait}초 대기 후 재시도...")
                time.sleep(wait)
            elif ("503" in err or "UNAVAILABLE" in err) and attempt < max_retries - 1:
                time.sleep(5 * (attempt + 1))
            else:
                raise


def analyze_version(client, version_title: str, content: str, url: str) -> tuple:
    system = "주어진 양식대로만 출력하세요. 이모지 사용 금지. 서론, 결론, 부연 설명 포함 금지."
    prompt = f"""아래는 {version_title}에 대한 실제 취재 기사 내용입니다.

출처: {url}
내용: {content}

위 기사의 실제 내용만 사용해서 아래 세 섹션을 한국어로 작성하세요.

[업데이트 요약]
기사에서 언급된 주요 변경사항을 bullet로 작성

[SOOP 앱 영향도]
SOOP 앱 기능 목록:
{SOOP_FEATURES}
위 기능 기준으로 이번 iOS 업데이트가 미치는 영향을 bullet로 작성.
영향 없는 항목은 생략.

[QA 집중 포인트]
SOOP 앱 QA 담당자가 집중 테스트해야 할 항목을 우선순위 순으로 bullet로 작성"""

    raw = generate_with_retry(client, GEMINI_MODEL, system, prompt)

    def parse(label):
        m = re.search(rf'\[{label}\]([\s\S]*?)(?=\[|$)', raw)
        return m.group(1).strip() if m else ""

    return parse("업데이트 요약"), parse("SOOP 앱 영향도"), parse("QA 집중 포인트")


def save_to_cache(entry: dict):
    cache = []
    if os.path.exists(CACHE_FILE):
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            cache = json.load(f)
    cache = [c for c in cache if c["version"] != entry["version"]]
    cache.append(entry)
    cache = cache[:10]
    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)


def main():
    print("=" * 55)
    print("beta_cache.json 초기 데이터 채우기")
    print("=" * 55)

    if not GEMINI_API_KEY:
        raise ValueError("GEMINI_API_KEY 환경변수가 없습니다.")

    client = genai.Client(api_key=GEMINI_API_KEY)
    success = 0

    for i, item in enumerate(BETAS_TO_CACHE, 1):
        # 이미 캐시에 있으면 스킵
        cache = []
        if os.path.exists(CACHE_FILE):
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                cache = json.load(f)
        if any(c["version"] == item["title"] for c in cache):
            print(f"  이미 캐시에 있음 — 스킵")
            success += 1
            continue

        print(f"\n[{i}/{len(BETAS_TO_CACHE)}] {item['title']}")

        print(f"  크롤링...", end=" ", flush=True)
        content = fetch_article_content(item["article_url"])
        if not content:
            print("실패 — 스킵")
            continue
        print("완료")

        print(f"  Gemini 분석...", end=" ", flush=True)
        summary, impact, qa = analyze_version(client, item["title"], content, item["article_url"])
        print("완료")

        entry = {
            "version":    item["title"],
            "date":       item["date"],
            "summary":    summary,
            "impact":     impact,
            "qa":         qa,
            "source_url": item["article_url"],
            "ref_url":    get_release_notes_url(item["title"]),
            "is_new":     False,
        }
        save_to_cache(entry)
        success += 1
        print(f"  캐시 저장 완료")

        if i < len(BETAS_TO_CACHE):
            time.sleep(2)

    print(f"\n완료! {success}/{len(BETAS_TO_CACHE)}개 캐시 저장됨")
    print(f"이제 ios_soop_teams_notifier_gemini.py 를 실행하면 캐시 데이터가 Teams에 전송됩니다.")
    print("=" * 55)


if __name__ == "__main__":
    main()