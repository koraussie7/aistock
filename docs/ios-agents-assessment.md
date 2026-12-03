# ios-agents 평가 — V1.2 스마트폰 클라이언트 관점

**작성일**: 2026-12-03
**대상**: `~/CodeGPT/ios-agents/` (V1.2 워크스페이스 밖, 형제 디렉터리)
**목적**: 세 개의 iPhone 자동화 저장소가 V1.2의 "스마트폰 음성 인터페이스"에 재사용 가능한지 판정

---

## 1. 확인된 사실 (VERIFIED — 직접 조회)

| 저장소 | GitHub | HEAD | 로컬 수정 | 라이선스 |
|---|---|---|---|---|
| `esp32-iphone-agent` | onehumanbeing/esp32-iphone-agent | `4786f42` App 1.0.14 | 없음 (clean) | MIT (NOTICE: 출처 표기 필수) |
| `phoneagent` | rounak/PhoneAgent | `4f0e201` | 없음 (clean) | MIT |
| `poki` | JosssphZhou/poki | `e76bb23` Setup 0.2.11 | 없음 (clean) | **AGPL-3.0-only** |

세 저장소 모두 상류 저장소의 깨끗한 클론이며 로컬 변경이 없다.
`ios-agents/` 루트에 작업 지시서/브리핑 파일은 없다.

### 1.1 각 저장소의 실제 역할

| 저장소 | 무엇을 하는가 | 핵심 기술 |
|---|---|---|
| **esp32-iphone-agent** | $7 ESP32-S3 보드로 iPhone을 "사람처럼" 조작. AirPlay로 화면을 보고, USB/BT HID로 탭/입력 | ESP32 펌웨어, AirPlay, HID, Python 서버 |
| **phoneagent** | iOS/Android 기기를 외부(Codex/OpenClaw)에서 조작하는 브리지. 앱 내 에이전트 루프 포함 | SwiftUI, XCTest runner, JSON-RPC 45678, adb |
| **poki** | 실제 iPhone을 탭/타이핑/스와이프하는 에이전트 (iOS/macOS/Windows) | Swift, idb, Xcode 프로젝트 |

### 1.2 V1.2에 필요한 것과의 대조

V1.2가 스마트폰에 요구하는 것: 한국어 음성 입출력, LiveKit WebRTC 세션, 텍스트 채팅 폴백, 시장/계좌 화면, 주문 승인, 긴급 정지.

| 요구사항 | esp32 | phoneagent | poki |
|---|---|---|---|
| LiveKit / WebRTC 지원 | ❌ (`LiveKit`·`WebRTC` 문자열 0건) | ❌ (0건) | ❌ (0건) |
| 마이크 입력 | ❌ (HID 출력 위주) | ✅ `SpeechProcessor.swift`, 음성 프롬프트 | ❌ |
| 웨이크워드 | ❌ | ✅ "always-on mode with custom wake word" | ❌ |
| 실시간 양방향 오디오 | ❌ | ❌ (요청/응답 단발) | ❌ |
| 텍스트 채팅 UI | ❌ | ✅ `PromptView` | ❌ |
| iPhone을 조작함 | ✅ (최대 강점) | ✅ | ✅ |

→ 세 저장소 모두 V1.2의 음성 인터페이스 자체가 될 수 없다. LiveKit/WebRTC가 어디에도 없다.
→ 대신 공통점은 "iPhone을 조작한다"는 것이다. 이건 V1.2가 요구한 것이 아니다.

---

## 2. 판정: V1.2 스마트폰 클라이언트로는 부적합

V1.2의 스마트폰 클라이언트는 사용자가 AI와 직접 대화하는 앱이다.
세 저장소는 AI가 사용자 대신 iPhone을 조작하는 도구다. 목적이 반대다.

| 위험 | 내용 |
|---|---|
| **AGPL-3.0 (poki)** | poki 코드를 V1.2에 통합하면 V1.2 전체 소스 공개 의무가 생길 수 있다. 개인 전용이라도 네트워크로 제공하면 조항이 걸린다. |
| **MIT 출처 표기 (esp32)** | NOTICE에 따라 README·데모에 출처 표기 필수. |
| **실기기 조작 자동화** | 사용자 기기를 AI가 조작하는 기능은 브로커 앱 접근·2FA 우회로 이어질 수 있어, 금융 시스템에서 특히 위험하다. 금융 앱 자동화는 각 증권사 약관 위반 소지가 크다. |
| **V1.2 명세 범위 밖** | V1.2 §3.2는 "음성 대화 / 시장 요약 / 관심종목 / 계좌 / 전략 / 백테스트 / 모의매매 / 주문 승인 / 긴급정지" 화면을 요구한다. 기기 조작은 어디에도 없다. |

---

## 3. 현재 로컬 환경 상태 (VERIFIED)

```
Xcode.app                    존재 (/Applications/Xcode.app)
xcode-select 활성 경로       /Library/Developer/CommandLineTools  ← Xcode 아님
xcodebuild                   실행 불가 (위 이유)
xcrun simctl                 실행 불가 (같은 이유)
swift                        6.3.3 (x86_64)
node                         v26.8.1
USB 연결된 iPhone            없음
```

→ iOS 빌드/시뮬레이터 실행은 지금 불가능하다. `sudo xcode-select -s /Applications/Xcode.app` 로 전환하면 가능해진다. (시스템 전역 설정을 바꾸는 일이라 사용자 확인 없이 하지 않았다.)

---

## 4. 권장 방향

V1.2의 스마트폰 클라이언트는 LiveKit 공식 SDK 위에 만드는 것이 맞다.

| 방향 | 설명 |
|---|---|
| **1순위: H5 웹앱 (현재 PHASE 1)** | 이미 `dashboard/web/test-client.html` 로 검증됨. 스마트폰 브라우저에서 바로 음성+텍스트. iOS Safari가 LiveKit WebRTC 지원. 배포·업데이트가 가장 빠르고 앱 심사 불필요. |
| **2순위: 네이티브 Swift 앱** | LiveKit 공식 iOS SDK(`livekit-client-swift`) 사용. 웨이크워드/백그라운드 오디오가 필요해질 때. |

`ios-agents/`의 세 저장소는 이 경로에 쓰이지 않는다.

### `ios-agents/`를 계속 쓰고 싶다면

- **esp32-iphone-agent**: 폰을 물리적 HID로 조작. V1.2의 "승인" 단계에서 기기 화면을 원격으로 누르는 용도는 금융 보안상 권장하지 않는다.
- **phoneagent**: XCTest 브리지. 개발 중 시뮬레이터 자동화 테스트에는 쓸 수 있다.
- **poki**: AGPL-3.0. V1.2 코드베이스에 통합하지 않는 것을 권장한다.

---

## 5. 결론 및 질문

`ios-agents/` 는 V1.2 음성 트레이딩 클라이언트와 목적이 다르고 기술 기반(LiveKit/WebRTC)도 없다.
그래서 V1.2의 "ios-agents 작업"이라고 단정하기 어렵다.

다음 중 어느 것인지 알려주면 바로 진행한다.

**(A)** 이 세 저장소 중 하나를 빌드/실행해서 동작을 확인하고 싶다
→ 먼저 `xcode-select` 전환과 Xcode 라이선스 동의가 필요. 어떤 저장소인지 지정 필요.

**(B)** V1.2의 스마트폰 클라이언트를 만들고 싶다 (ios-agents와 무관)
→ H5 앱을 완성하거나, LiveKit iOS SDK 기반 Swift 앱을 새로 만든다.

**(C)** 이 세 저장소를 분석/문서화만 하고 싶다
→ 세 저장소의 아키텍처·재사용 포인트를 정리한 문서를 만든다.

**(D)** 다른 목적이 있다
→ 알려주면 그에 맞게 진행한다.

---

**문서 종료 / docs/ios-agents-assessment.md**
