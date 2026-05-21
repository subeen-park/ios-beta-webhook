"""
iOS 베타 → SOOP 팀즈 알리미

실행 모드:
  python ios_soop_teams_notifier_gemini.py --mode daily   # 새 베타 있을 때만 전송
  python ios_soop_teams_notifier_gemini.py --mode weekly  # 매주 월요일 현황 요약 전송
"""

from dotenv import load_dotenv
load_dotenv()

import os
import re
import sys
import json
import time
import warnings
import requests
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from google import genai
from google.genai import types

warnings.filterwarnings("ignore", message="Unverified HTTPS request")

# ── 설정 ──────────────────────────────────────────────
GEMINI_API_KEY    = os.environ.get("GEMINI_API_KEY", "")
TEAMS_WEBHOOK_URL = os.environ.get("TEAMS_WEBHOOK_URL", "")
GEMINI_MODEL      = "gemini-2.5-flash-lite"

APPLE_RSS    = "https://developer.apple.com/news/releases/rss/releases.rss"
MAX_VERSIONS = 5
SSL_VERIFY   = False
SENT_LOG     = "sent_versions.json"
CACHE_FILE   = "beta_cache.json"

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

HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"}
# ─────────────────────────────────────────────────────


# ── 캐시 / 전송 기록 ──────────────────────────────────
def load_cache() -> list:
    if not os.path.exists(CACHE_FILE):
        return []
    with open(CACHE_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def save_to_cache(analysis: dict):
    cache = load_cache()
    cache = [c for c in cache if c["version"] != analysis["version"]]
    cache.insert(0, analysis)
    cache = cache[:10]
    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)

def load_sent() -> set:
    if not os.path.exists(SENT_LOG):
        return set()
    with open(SENT_LOG, "r", encoding="utf-8") as f:
        return set(json.load(f))

def save_sent(version: str):
    sent = load_sent()
    sent.add(version)
    with open(SENT_LOG, "w", encoding="utf-8") as f:
        json.dump(list(sent), f, ensure_ascii=False)


# ── 유틸 ───────────────────────────────────────────────
def get_release_notes_url(version_title: str) -> str:
    match = re.search(r"(\d+\.\d+)", version_title)
    if match:
        ver = match.group(1).replace(".", "_")
        return f"https://developer.apple.com/documentation/ios-ipados-release-notes/ios-ipados-{ver}-release-notes"
    return "https://developer.apple.com/documentation/ios-ipados-release-notes"

def fetch_ios_betas_from_rss() -> list:
    try:
        res = requests.get(APPLE_RSS, timeout=10, verify=SSL_VERIFY)
        res.raise_for_status()
        root = ET.fromstring(res.content)
        items = []
        for item in root.find("channel").findall("item"):
            title    = item.findtext("title", "")
            date_str = item.findtext("pubDate", "")
            if "ios" in title.lower() and any(k in title.lower() for k in ["beta", "rc", "release candidate"]):
                try:
                    date = datetime.strptime(date_str[:16], "%a, %d %b %Y").strftime("%Y-%m-%d")
                except Exception:
                    date = date_str[:10]
                items.append({"title": title, "date": date, "article_url": ""})
            if len(items) >= MAX_VERSIONS:
                break
        return items
    except Exception:
        return []

def build_macrumors_url_candidates(version_title: str, date_str: str) -> list:
    match = re.search(r"iOS (\d+)\.(\d+) beta (\d+)", version_title, re.IGNORECASE)
    if not match:
        return []
    major, minor, beta_num = match.groups()
    try:
        date_obj = datetime.strptime(date_str[:10], "%Y-%m-%d")
    except Exception:
        return []
    candidates = []
    for delta in range(-3, 4):
        d = date_obj + timedelta(days=delta)
        y, m, day = d.strftime("%Y"), d.strftime("%m"), d.strftime("%d")
        if beta_num == "1":
            candidates += [
                f"https://www.macrumors.com/{y}/{m}/{day}/everything-new-in-ios-{major}-{minor}-beta-1/",
                f"https://9to5mac.com/{y}/{m}/{day}/everything-new-ios-{major}-{minor}-beta-1/",
            ]
        else:
            candidates += [
                f"https://www.macrumors.com/{y}/{m}/{day}/apple-seeds-ios-{major}-{minor}-beta-{beta_num}/",
                f"https://9to5mac.com/{y}/{m}/{day}/ios-{major}-{minor}-beta-{beta_num}/",
            ]
    return candidates

def find_article_url(version_title: str, date_str: str, preset_url: str = "") -> str:
    if preset_url:
        try:
            res = requests.get(preset_url, timeout=8, headers=HEADERS, verify=SSL_VERIFY)
            if res.status_code == 200 and len(res.text) > 1000:
                return preset_url
        except Exception:
            pass
    for url in build_macrumors_url_candidates(version_title, date_str):
        try:
            res = requests.get(url, timeout=8, headers=HEADERS, verify=SSL_VERIFY)
            if res.status_code == 200 and len(res.text) > 1000:
                return url
        except Exception:
            continue
    return ""

def fetch_article_content(url: str) -> str:
    if not url:
        return ""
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
        print(f"  크롤링 오류: {e}")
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
                wait_match = re.search(r"retry in (\d+)", err)
                wait = int(wait_match.group(1)) + 5 if wait_match else 60
                print(f"    한도 초과. {wait}초 대기 후 재시도...")
                time.sleep(wait)
            elif ("503" in err or "UNAVAILABLE" in err) and attempt < max_retries - 1:
                time.sleep(5 * (attempt + 1))
            else:
                raise

def analyze_version(client, version_title: str, article_content: str, article_url: str) -> tuple:
    system = "주어진 양식대로만 출력하세요. 이모지 사용 금지. 서론, 결론, 부연 설명 포함 금지."
    prompt = f"""아래는 {version_title}에 대한 실제 취재 기사 내용입니다.

출처: {article_url}
내용: {article_content}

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


# ── Teams 카드 빌더 ────────────────────────────────────
def build_card(analyses: list, mode: str, has_new: bool) -> dict:
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")

    if mode == "daily":
        new_count = sum(1 for a in analyses if a.get("is_new"))
        title    = f"새로운 iOS 베타 {new_count}개 업데이트"
        subtitle = f"신규 베타 {new_count}개 · {timestamp}"
    else:  # weekly
        title    = "iOS 베타 주간 현황"
        subtitle = f"최근 분석된 베타 {len(analyses)}개 · {timestamp}"

    body = [
        {"type": "TextBlock", "text": title, "weight": "Bolder", "size": "Large",
         "color": "Accent" if has_new else "Default"},
        {"type": "TextBlock", "text": subtitle, "isSubtle": True, "size": "Small", "spacing": "Small"},
        {"type": "TextBlock", "text": "버전을 클릭하면 상세 내용을 확인할 수 있습니다.",
         "isSubtle": True, "size": "Small", "wrap": True, "spacing": "Small"}
    ]

    for i, item in enumerate(analyses, 1):
        vid    = f"ver{i}"
        is_new = item.get("is_new", False)
        badge  = "  ★ NEW" if is_new else ""
        content_items = []

        if item.get("summary"):
            content_items += [
                {"type": "TextBlock", "text": "업데이트 요약", "weight": "Bolder", "color": "Accent", "size": "Small"},
                {"type": "TextBlock", "text": item["summary"], "wrap": True, "size": "Small", "spacing": "Small"}
            ]
        if item.get("impact"):
            content_items += [
                {"type": "TextBlock", "text": "SOOP 앱 영향도", "weight": "Bolder", "color": "Accent", "size": "Small", "spacing": "Medium"},
                {"type": "TextBlock", "text": item["impact"], "wrap": True, "size": "Small", "spacing": "Small"}
            ]
        if item.get("qa"):
            content_items += [
                {"type": "TextBlock", "text": "QA 집중 포인트", "weight": "Bolder", "color": "Accent", "size": "Small", "spacing": "Medium"},
                {"type": "TextBlock", "text": item["qa"], "wrap": True, "size": "Small", "spacing": "Small"}
            ]

        link_actions = [{"type": "Action.OpenUrl", "title": "Apple 릴리즈 노트", "url": item.get("ref_url", "")}]
        if item.get("source_url"):
            link_actions.append({"type": "Action.OpenUrl", "title": "MacRumors 기사", "url": item["source_url"]})
        content_items.append({"type": "ActionSet", "spacing": "Medium", "actions": link_actions})

        body.append({
            "type": "Container",
            "separator": True,
            "spacing": "Medium",
            "items": [
                {
                    "type": "ActionSet",
                    "actions": [{"type": "Action.ToggleVisibility",
                                 "title": f"{item['version']}  ({item['date']}){badge}  ▼",
                                 "targetElements": [vid]}]
                },
                {
                    "type": "Container",
                    "id": vid,
                    "isVisible": is_new,
                    "style": "emphasis",
                    "items": content_items
                }
            ]
        })

    return {
        "type": "message",
        "attachments": [{
            "contentType": "application/vnd.microsoft.card.adaptive",
            "contentUrl": None,
            "content": {
                "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                "type": "AdaptiveCard",
                "version": "1.2",
                "body": body
            }
        }]
    }

def send_to_teams(payload: dict) -> None:
    res = requests.post(
        TEAMS_WEBHOOK_URL,
        headers={"Content-Type": "application/json"},
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        timeout=15,
        verify=SSL_VERIFY,
    )
    if not res.ok:
        print(f"  응답: {res.status_code} / {res.text[:300]}")
    res.raise_for_status()


# ── 모드별 실행 ────────────────────────────────────────
def run_daily():
    """새 베타 있을 때만 전송 (평일만)"""
    print("[daily 모드] 새 베타 확인 중...")

    # 주말이면 종료 (토=5, 일=6)
    weekday = datetime.now().weekday()
    if weekday >= 5:
        print("주말 — 전송하지 않습니다. (주말 베타는 월요일 weekly에서 포함됩니다)")
        return

    rss_betas = fetch_ios_betas_from_rss()
    sent      = load_sent()
    new_betas = [b for b in rss_betas if b["title"] not in sent]

    if not new_betas:
        print("새 베타 없음 — 종료합니다.")
        return

    print(f"새 베타 {len(new_betas)}개 발견: {[b['title'] for b in new_betas]}")
    client = genai.Client(api_key=GEMINI_API_KEY)
    analyses = []

    for i, item in enumerate(new_betas, 1):
        print(f"\n  [{i}/{len(new_betas)}] {item['title']} ★ NEW")
        print(f"    기사 탐색...", end=" ", flush=True)
        article_url = find_article_url(item["title"], item["date"])
        if not article_url:
            print("없음 — 스킵")
            continue
        print(f"발견\n    {article_url}")

        print(f"    크롤링...", end=" ", flush=True)
        content = fetch_article_content(article_url)
        if not content:
            print("실패 — 스킵")
            continue
        print("완료")

        print(f"    Gemini 분석...", end=" ", flush=True)
        summary, impact, qa = analyze_version(client, item["title"], content, article_url)
        print("완료")

        entry = {
            "version":    item["title"],
            "date":       item["date"],
            "summary":    summary,
            "impact":     impact,
            "qa":         qa,
            "source_url": article_url,
            "ref_url":    get_release_notes_url(item["title"]),
            "is_new":     True,
        }
        analyses.append(entry)
        save_to_cache(entry)
        save_sent(item["title"])
        if i < len(new_betas):
            time.sleep(2)

    if analyses:
        print("\nTeams로 전송 중...")
        send_to_teams(build_card(analyses, "daily", has_new=True))
        print("전송 완료!")


def run_weekly():
    """매주 월요일 최신 베타 현황 요약 전송
    - 오늘 daily로 이미 새 베타를 보냈으면 스킵
    - 주말에 나온 새 베타도 캐시에 포함되어 있으면 함께 표시
    """
    print("[weekly 모드] 주간 현황 전송 중...")

    # 오늘 daily가 새 베타를 이미 전송했는지 확인
    today_str = datetime.now().strftime("%Y-%m-%d")
    cache = load_cache()

    today_new = [c for c in cache if c.get("date", "") == today_str]
    if today_new:
        print(f"오늘 daily에서 이미 새 베타({today_new[0]['version']})를 전송했습니다 — weekly 스킵")
        return

    if not cache:
        print("캐시 없음 — 종료합니다.")
        return

    # 주말(토~일)에 나온 미전송 베타가 있으면 weekly에서 NEW 표시
    sent    = load_sent()
    display = []
    for item in cache[:MAX_VERSIONS]:
        c = dict(item)
        c["is_new"] = c["version"] not in sent
        display.append(c)

    has_new = any(d["is_new"] for d in display)

    send_to_teams(build_card(display, "weekly", has_new=has_new))
    print("전송 완료!")


# ── 메인 ─────────────────────────────────────────────
def main():
    mode = "daily"
    if "--mode" in sys.argv:
        idx = sys.argv.index("--mode")
        if idx + 1 < len(sys.argv):
            mode = sys.argv[idx + 1]

    print("=" * 55)
    print(f"iOS 베타 → SOOP 팀즈 알리미 [{mode} 모드]")
    print("=" * 55)

    if not GEMINI_API_KEY:
        raise ValueError("GEMINI_API_KEY 환경변수가 없습니다.")


    if mode == "daily":
        run_daily()
    elif mode == "weekly":
        run_weekly()
    else:
        print(f"알 수 없는 모드: {mode}. --mode daily 또는 --mode weekly 를 사용하세요.")

    print("=" * 55)


if __name__ == "__main__":
    main()