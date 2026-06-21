import asyncio
import re
import subprocess
from pathlib import Path

LOG_DIR = Path("/tmp/npytx-logs")
LOG_DIR.mkdir(exist_ok=True)

# CSI, OSC, two-char ESC, bare ESC, backspace/bell/SOH/STX control chars
ANSI_RE = re.compile(
    r"\x1b(?:"
    r"\[[0-?]*[ -/]*[@-~]"
    r"|\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|[@-Z\\-_]"
    r")"
    r"|\x1b"
    r"|[\x00-\x08\x0b\x0c\x0e-\x1f]"  # non-printable control chars (keep \t \n \r)
)


def _run(cmd: list[str]) -> tuple[bool, str, str]:
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.returncode == 0, r.stdout, r.stderr


def _strip(text: str) -> str:
    return ANSI_RE.sub("", text).replace("\r", "")


class SessionManager:
    def __init__(self):
        # sid -> {log_file, agy_args}
        self._sessions: dict[str, dict] = {}
        self._sync_from_tmux()

    def _sync_from_tmux(self):
        """서버 재시작 시 기존 tmux 세션과 동기화."""
        ok, out, _ = _run(["tmux", "list-sessions", "-F", "#S"])
        if not ok:
            return
        for sid in out.strip().splitlines():
            if sid and sid not in self._sessions:
                log_file = LOG_DIR / f"{sid}.log"
                self._sessions[sid] = {
                    "log_file": str(log_file),
                    "agy_args": [],
                    "recovered": True,
                }

    # ------------------------------------------------------------------
    # 세션 생명주기
    # ------------------------------------------------------------------

    def start(self, session_id: str, agy_args: list[str], command: str = "agy") -> tuple[bool, str]:
        if self.is_alive(session_id):
            return False, f"session '{session_id}' already exists"

        log_file = LOG_DIR / f"{session_id}.log"
        log_file.touch()

        agy_cmd = command + (" " + " ".join(agy_args) if agy_args else "")

        ok, _, err = _run([
            "tmux", "new-session",
            "-d",                  # detached
            "-s", session_id,
            "-x", "220",           # terminal width
            "-y", "50",            # terminal height
            agy_cmd,
        ])
        if not ok:
            return False, err.strip()

        # 출력을 로그 파일에 연속 기록
        _run([
            "tmux", "pipe-pane",
            "-o",                  # 이미 파이프 중이면 토글
            "-t", session_id,
            f"cat >> {log_file}",
        ])

        self._sessions[session_id] = {
            "log_file": str(log_file),
            "command": command,
            "agy_args": agy_args,
        }
        return True, str(log_file)

    def stop(self, session_id: str) -> bool:
        _run(["tmux", "kill-session", "-t", session_id])
        self._sessions.pop(session_id, None)
        return True

    def is_alive(self, session_id: str) -> bool:
        ok, _, _ = _run(["tmux", "has-session", "-t", session_id])
        return ok

    def list_sessions(self) -> dict:
        self._sync_from_tmux()
        return {
            sid: {**meta, "alive": self.is_alive(sid)}
            for sid, meta in self._sessions.items()
        }

    # ------------------------------------------------------------------
    # 입력
    # ------------------------------------------------------------------

    def send(self, session_id: str, text: str, enter: bool = True) -> tuple[bool, str]:
        if not self.is_alive(session_id):
            return False, f"session '{session_id}' not found or dead"

        # 텍스트와 Enter를 분리 전송: 멀티바이트(한글 등) 입력 시
        # 한 번에 보내면 Enter가 IME 버퍼 처리 전에 소비될 수 있음
        ok, _, err = _run(["tmux", "send-keys", "-t", session_id, text])
        if not ok:
            return False, err.strip()
        if enter:
            ok, _, err = _run(["tmux", "send-keys", "-t", session_id, "Enter"])
        return ok, err.strip()

    def send_keys(self, session_id: str, keys: str) -> tuple[bool, str]:
        """tmux key 이름 직접 전송 (예: 'C-c', 'Escape', 'Up')."""
        if not self.is_alive(session_id):
            return False, f"session '{session_id}' not found or dead"
        ok, _, err = _run(["tmux", "send-keys", "-t", session_id, keys])
        return ok, err.strip()

    # ------------------------------------------------------------------
    # 출력
    # ------------------------------------------------------------------

    def snapshot(self, session_id: str) -> tuple[bool, str]:
        """현재 화면 스냅샷 (tmux visible pane)."""
        ok, out, _ = _run(["tmux", "capture-pane", "-p", "-t", session_id])
        if not ok:
            return False, ""
        return True, _strip(out)

    def log_path(self, session_id: str) -> Path | None:
        meta = self._sessions.get(session_id)
        if meta:
            return Path(meta["log_file"])
        log_file = LOG_DIR / f"{session_id}.log"
        return log_file if log_file.exists() else None

    async def stream_log(self, session_id: str, from_byte: int = 0):
        """
        로그 파일을 라인 단위로 tail -f. ANSI/제어문자 제거 후 yield (line, offset).
        UTF-8 경계 안전: 불완전한 멀티바이트는 다음 청크로 이월.
        """
        log = self.log_path(session_id)
        if log is None:
            return

        buf = b""
        with log.open("rb") as f:
            f.seek(from_byte)
            while True:
                chunk = f.read(8192)
                if chunk:
                    buf += chunk
                    # \r\n 또는 \n 기준으로 분리, 라인마다 현재 offset yield
                    while b"\n" in buf:
                        line_b, buf = buf.split(b"\n", 1)
                        line = line_b.replace(b"\r", b"").decode("utf-8", errors="replace")
                        cleaned = _strip(line).strip()
                        if cleaned:
                            # 버퍼 미소비분을 제외한 실제 소비 위치
                            yield cleaned, f.tell() - len(buf)
                else:
                    if not self.is_alive(session_id):
                        # 버퍼 잔여분 처리
                        if buf:
                            line = buf.decode("utf-8", errors="replace")
                            cleaned = _strip(line).strip()
                            if cleaned:
                                yield cleaned, f.tell()
                        break
                    await asyncio.sleep(0.15)
