# npytx

agy(Antigravity), Codex, Claude Code 등 인터랙티브 CLI를 원격에서 HTTP/SSE로 제어하기 위한 브리지 서버.

tmux가 CLI 프로세스를 호스트에서 독립적으로 유지하고, FastAPI 서버가 HTTP API를 통해 입출력을 중계한다.
VPN 환경에서 AP 전환 등으로 연결이 끊겨도 세션과 로그는 유지된다.

---

## 구조

```
원격 클라이언트 (HTTP / SSE)
        │
        ▼
FastAPI 서버 (main.py)
        │
        ▼
SessionManager (session.py)
        ├── tmux 세션  →  CLI 프로세스 (호스트에서 계속 실행)
        └── /tmp/npytx-logs/{세션ID}.log  (출력 전체 누적)
```

---

## 지원 CLI

`command` 파라미터로 실행할 CLI를 자유롭게 지정할 수 있다.

| CLI | 실행 명령 | 특징 |
|---|---|---|
| Antigravity | `agy` | WebSearch 도구 내장, 날씨 등 실시간 정보 바로 검색 |
| OpenAI Codex | `codex` | curl 등 시스템 도구 직접 실행, 권한 프롬프트 처리 |
| Claude Code | `claude` | 도구 실행 승인 플로우, 세션 연속성 |

---

## 설치 및 시작

### 사전 요구사항

- Python 3.11+
- tmux
- 제어할 CLI (agy / codex / claude 등)

### 패키지 설치

```bash
pip install fastapi "uvicorn[standard]"
```

### 서버 시작

```bash
cd ~/npytx
./start.sh          # 기본 포트 9100
./start.sh 8080     # 포트 지정
```

### 서버 종료

```bash
pkill -f "uvicorn main:app"
```

### Swagger UI

서버 실행 후 브라우저에서 확인:

```
http://<호스트>:9100/docs
```

---

## API 레퍼런스

### 세션 관리

#### 세션 생성

```
POST /sessions
```

```json
{
  "session_id": "work1",   // 생략 시 8자리 UUID 자동 부여
  "command": "agy",        // 실행할 CLI 명령 (기본값: "agy")
  "agy_args": []           // 추가 인자 (예: ["--model", "gpt-4o"])
}
```

응답:

```json
{
  "session_id": "work1",
  "log_file": "/tmp/npytx-logs/work1.log"
}
```

내부적으로 `tmux new-session -d -s work1 "agy"` 를 실행하고, 이후 모든 출력을 로그 파일에 누적 기록한다.

---

#### 세션 목록 조회

```
GET /sessions
```

응답:

```json
{
  "work1": {
    "log_file": "/tmp/npytx-logs/work1.log",
    "command": "agy",
    "agy_args": [],
    "alive": true
  }
}
```

`alive` 는 tmux 세션 생존 여부를 실시간으로 확인한 값이다. 서버 재시작 시 기존 tmux 세션을 자동으로 감지(`recovered: true`)한다.

---

#### 세션 종료

```
DELETE /sessions/{session_id}
```

tmux 세션을 강제 종료한다. 로그 파일은 삭제되지 않는다.

---

### 입력 전송

#### 텍스트 입력

```
POST /sessions/{session_id}/input
```

```json
{
  "text": "이 코드의 버그를 찾아줘",
  "enter": true   // false 이면 개행 없이 전송
}
```

`tmux send-keys`를 통해 CLI의 stdin에 주입한다.  
CLI가 역질문(확인, 선택 메뉴 등)을 하는 경우에도 동일하게 사용한다.

> **한글 입력 참고**: 텍스트와 Enter를 내부적으로 분리 전송하여 멀티바이트 입력 시 발생하는 타이밍 문제를 방지한다.

---

#### 특수 키 전송

```
POST /sessions/{session_id}/keys
```

```json
{ "keys": "C-c" }
```

tmux 키 이름을 그대로 사용한다. 주요 키:

| 키 이름 | 의미 |
|---|---|
| `C-c` | Ctrl+C (작업 중단) |
| `Escape` | ESC |
| `Up` / `Down` | 화살표 (메뉴 탐색) |
| `Enter` | 엔터 |
| `C-d` | EOF / 종료 |

---

### 출력 수신

#### SSE 스트리밍 (실시간)

```
GET /sessions/{session_id}/output?from_byte=0
```

`text/event-stream` 형식으로 로그를 실시간 전송한다. ANSI 이스케이프 코드와 제어 문자를 제거한 순수 텍스트만 전달된다.

각 이벤트 형식:

```
data: CLI의 출력 한 줄
id: 4096

data: 다음 줄
id: 4217
```

`id` 값은 로그 파일의 바이트 오프셋이다.  
연결이 끊겼다가 재접속할 때 이 값을 `from_byte`에 지정하면 해당 줄 다음부터 이어받는다.

**브라우저 EventSource 예시:**

```javascript
let lastId = 0;

function connect() {
  const es = new EventSource(
    `http://host:9100/sessions/work1/output?from_byte=${lastId}`
  );
  es.onmessage = (e) => {
    console.log(e.data);
    lastId = e.lastEventId;  // 브라우저가 id 필드를 자동 파싱
  };
  es.onerror = () => {
    es.close();
    setTimeout(connect, 1000);  // 1초 후 재연결
  };
}
connect();
```

**curl 예시:**

```bash
# 처음부터 전체 수신
curl -N "http://host:9100/sessions/work1/output?from_byte=0"

# 오프셋 4096부터 이어받기
curl -N "http://host:9100/sessions/work1/output?from_byte=4096"
```

---

#### 현재 화면 스냅샷

```
GET /sessions/{session_id}/snapshot
```

SSE 스트리밍 없이 현재 CLI 화면에 보이는 내용을 즉시 반환한다.  
응답 완료 여부 확인이나 현재 상태 빠른 조회 시 사용한다.

```json
{
  "content": "Antigravity CLI 1.0.10\n...\n> \n"
}
```

---

## 사용 시나리오

### 기본 대화 흐름

```bash
HOST=192.168.1.100
PORT=9100

# 1. 세션 생성
curl -X POST http://$HOST:$PORT/sessions \
  -H "Content-Type: application/json" \
  -d '{"session_id": "work1", "command": "agy"}'

# 2. 출력 구독 (별도 터미널 또는 백그라운드)
curl -N "http://$HOST:$PORT/sessions/work1/output?from_byte=0"

# 3. 질문 전송
curl -X POST http://$HOST:$PORT/sessions/work1/input \
  -H "Content-Type: application/json" \
  -d '{"text": "main.py의 버그를 찾아줘"}'

# 4. CLI가 확인을 요청하면 응답
curl -X POST http://$HOST:$PORT/sessions/work1/input \
  -H "Content-Type: application/json" \
  -d '{"text": "y"}'

# 5. 작업 중단
curl -X POST http://$HOST:$PORT/sessions/work1/keys \
  -H "Content-Type: application/json" \
  -d '{"keys": "C-c"}'

# 6. 세션 종료
curl -X DELETE http://$HOST:$PORT/sessions/work1
```

---

### CLI별 사용 예시

#### Antigravity (agy) — 날씨 검색

```bash
# 세션 생성
curl -X POST http://host:9100/sessions \
  -d '{"session_id": "agy1", "command": "agy"}'

# 질문 전송
curl -X POST http://host:9100/sessions/agy1/input \
  -H "Content-Type: application/json" \
  -d '{"text": "오늘 서울 날씨 어때?"}'

# agy가 WebSearch 도구를 자동 실행하여 실시간 날씨 반환
# → 오늘(하지, 6월 21일) 맑음, 최고 28°C, 미세먼지 좋음

# 이어서 다음주 날씨 질문 (세션 문맥 유지)
curl -X POST http://host:9100/sessions/agy1/input \
  -H "Content-Type: application/json" \
  -d '{"text": "다음주 날씨는?"}'
# → 6월 22~28일 주간 예보 반환 (소나기 주의 등)
```

---

#### OpenAI Codex — 권한 프롬프트 처리

```bash
# 세션 생성
curl -X POST http://host:9100/sessions \
  -d '{"session_id": "codex1", "command": "codex"}'

# 디렉토리 신뢰 프롬프트가 나오면 승인
curl -X POST http://host:9100/sessions/codex1/input \
  -d '{"text": "1"}'

# 질문 전송
curl -X POST http://host:9100/sessions/codex1/input \
  -H "Content-Type: application/json" \
  -d '{"text": "오늘 날씨 어때?"}'

# codex가 역질문: "어느 지역 날씨를 볼까요?"
curl -X POST http://host:9100/sessions/codex1/input \
  -H "Content-Type: application/json" \
  -d '{"text": "서울"}'

# codex가 curl 실행 권한 요청 → 승인
curl -X POST http://host:9100/sessions/codex1/input \
  -d '{"text": "1"}'
# → Open-Meteo API로 서울 날씨 조회: 현재 27.5°C, 강수확률 2%
```

---

#### Claude Code — 도구 실행 승인 플로우

```bash
# 세션 생성
curl -X POST http://host:9100/sessions \
  -d '{"session_id": "claude1", "command": "claude"}'

# 질문 전송
curl -X POST http://host:9100/sessions/claude1/input \
  -H "Content-Type: application/json" \
  -d '{"text": "오늘 날씨 어때?"}'
# → "실시간 날씨 접근 불가, curl wttr.in 활용 권장"

# 도구 실행 요청
curl -X POST http://host:9100/sessions/claude1/input \
  -H "Content-Type: application/json" \
  -d '{"text": "curl wttr.in으로 서울 날씨 확인해줘"}'

# claude가 curl 실행 권한 요청 → 승인
curl -X POST http://host:9100/sessions/claude1/input \
  -d '{"text": "1"}'
# → 오늘 27~28°C, 구름 조금, 내일 밤 비 예보 (65%)
```

---

### AP 전환 후 재연결

```bash
# 끊기기 전 마지막으로 받은 id 값을 저장해두었다가
LAST_ID=8192

# 재연결 시 from_byte 에 지정
curl -N "http://$HOST:$PORT/sessions/work1/output?from_byte=$LAST_ID"
```

끊긴 동안 CLI가 진행한 작업 결과가 해당 오프셋부터 이어서 전달된다.  
VPN 환경에서 AP 전환이 발생하더라도 세션과 로그는 호스트 tmux 안에서 계속 유지된다.

---

### 서버 재시작 후 복구

서버가 재시작되면 현재 실행 중인 tmux 세션을 자동 감지한다.  
세션 목록에 `"recovered": true` 로 표시되며, 로그 파일이 남아 있으면 과거 이력도 `from_byte=0` 으로 조회 가능하다.

---

## 로그 파일

| 경로 | 내용 |
|---|---|
| `/tmp/npytx-logs/{세션ID}.log` | CLI의 전체 원시 출력 (ANSI 코드 포함) |

서버 API가 반환하는 텍스트는 ANSI/제어문자를 제거한 결과이며, 원시 로그 파일은 별도 유지된다.

---

## 파일 구성

```
npytx/
├── main.py          # FastAPI 앱 및 엔드포인트 정의
├── session.py       # tmux 세션 관리 및 로그 스트리밍
├── start.sh         # 서버 시작 스크립트
└── requirements.txt # 의존 패키지 목록
```
