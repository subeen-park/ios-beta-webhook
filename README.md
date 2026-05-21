# iOS Beta → SOOP Teams 알리미

Apple iOS 베타가 릴리즈될 때마다 MacRumors 기사를 자동 수집하고,
Gemini AI로 SOOP 앱 영향도와 QA 집중 포인트를 분석해
Microsoft Teams QA 채널로 자동 전송하는 자동화 스크립트입니다.

## 주요 기능

- Apple RSS 피드 기반 iOS 베타 자동 감지
- MacRumors / 9to5Mac 기사 자동 크롤링
- Gemini AI 분석: 업데이트 요약 / SOOP 앱 영향도 / QA 집중 포인트
- Teams Adaptive Card 형식으로 자동 전송
- 중복 전송 방지 및 캐시 이력 관리
- Daily / Weekly 두 가지 실행 모드 지원

## 실행 모드

| 모드 | 설명 |
|------|------|
| daily | 새 베타 감지 시 즉시 전송 (평일만) |
| weekly | 매주 월요일 최근 베타 5개 현황 요약 전송 |

## 설치 방법

```bash
pip install google-genai requests python-dotenv
```

## 환경 설정

프로젝트 폴더에 `.env` 파일 생성 후 아래 내용 입력:
GEMINI_API_KEY=your_gemini_api_key
TEAMS_WEBHOOK_URL=your_teams_webhook_url

- Gemini API 키: https://aistudio.google.com/apikey
- Teams 웹훅 URL: Teams 채널 → ··· → 워크플로 → 웹훅 링크 복사

## 실행 방법

```bash
# 새 베타 감지 모드
python ios_soop_teams_notifier_gemini.py --mode daily

# 주간 현황 모드
python ios_soop_teams_notifier_gemini.py --mode weekly
```

## 기술 스택

- Python
- Google Gemini AI (gemini-2.5-flash-lite)
- Microsoft Teams Webhook
- Windows 작업 스케줄러