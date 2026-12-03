"""QuantDinger 통합 — MCP 클라이언트 (PHASE 2, 조회 전용).

⚠️ 의존성 격리 (PHASE 2 에서 실제로 발견한 제약):
    livekit-agents[mcp]  →  mcp >= 2.2, < 3
    quantdinger-mcp 0.6  →  mcp >= 1.28.1, < 1.29
   두 요구 버전이 호환되지 않으므로 같은 Python 환경에 설치할 수 없다.
   따라서 quantdinger-mcp 는 **별도 venv/컨테이너**에서 실행하고,
   에이전트는 streamable-http 로 연결한다. (stdio 방식 사용 불가)
   상세: docs/phase-2-mcp.md §1
"""

from .client import (
    READONLY_TOOLS,
    WRITE_TOOLS,
    build_readonly_mcp_toolset,
    load_token_policy,
)

__all__ = [
    "READONLY_TOOLS",
    "WRITE_TOOLS",
    "build_readonly_mcp_toolset",
    "load_token_policy",
]
