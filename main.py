import uuid
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from session import SessionManager

app = FastAPI(title="npytx", description="agy 원격 제어 API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

mgr = SessionManager()


# ---------------------------------------------------------------------------
# 요청 모델
# ---------------------------------------------------------------------------

class StartRequest(BaseModel):
    session_id: Optional[str] = None
    command: str = "agy"       # 실행할 CLI 명령 (예: "agy", "codex")
    agy_args: list[str] = []   # 추가 인자


class InputRequest(BaseModel):
    text: str = ""
    enter: bool = True


class KeysRequest(BaseModel):
    keys: str  # tmux key 이름: "C-c", "Escape", "Up" 등


# ---------------------------------------------------------------------------
# 세션 관리
# ---------------------------------------------------------------------------

@app.post("/sessions", summary="새 agy 세션 시작")
def create_session(req: StartRequest):
    sid = req.session_id or str(uuid.uuid4())[:8]
    ok, info = mgr.start(sid, req.agy_args, req.command)
    if not ok:
        raise HTTPException(status_code=400, detail=info)
    return {"session_id": sid, "log_file": info}


@app.get("/sessions", summary="세션 목록 조회")
def list_sessions():
    return mgr.list_sessions()


@app.delete("/sessions/{session_id}", summary="세션 종료")
def stop_session(session_id: str):
    mgr.stop(session_id)
    return {"ok": True}


# ---------------------------------------------------------------------------
# 입력
# ---------------------------------------------------------------------------

@app.post("/sessions/{session_id}/input", summary="텍스트 입력 전송")
def send_input(session_id: str, req: InputRequest):
    ok, err = mgr.send(session_id, req.text, req.enter)
    if not ok:
        raise HTTPException(status_code=400, detail=err)
    return {"ok": True}


@app.post("/sessions/{session_id}/keys", summary="특수 키 전송 (C-c, Escape 등)")
def send_keys(session_id: str, req: KeysRequest):
    ok, err = mgr.send_keys(session_id, req.keys)
    if not ok:
        raise HTTPException(status_code=400, detail=err)
    return {"ok": True}


# ---------------------------------------------------------------------------
# 출력
# ---------------------------------------------------------------------------

@app.get("/sessions/{session_id}/snapshot", summary="현재 화면 스냅샷")
def snapshot(session_id: str):
    ok, content = mgr.snapshot(session_id)
    if not ok:
        raise HTTPException(status_code=404, detail="session not found or dead")
    return {"content": content}


@app.get("/sessions/{session_id}/output", summary="로그 SSE 스트리밍")
async def stream_output(session_id: str, from_byte: int = 0):
    """
    text/event-stream (SSE) 로 로그를 실시간 스트리밍합니다.
    from_byte: 이전 연결이 끊긴 위치부터 재개할 때 사용
    각 이벤트: data: <텍스트>\n\n  +  id: <byte_offset>\n\n
    """
    if mgr.log_path(session_id) is None:
        raise HTTPException(status_code=404, detail="session not found")

    async def generator():
        async for line, offset in mgr.stream_log(session_id, from_byte):
            # 라인마다 id: 발행 → AP 전환 등 중간 끊김 시 해당 라인 단위로 재개 가능
            yield f"data: {line}\nid: {offset}\n\n"

    return StreamingResponse(generator(), media_type="text/event-stream")
