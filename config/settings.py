"""AI Trading Agent V1.2 — 공통 설정 로더.

.env 를 읽고, 모든 컴포넌트가 같은 방식으로 설정에 접근하도록 한다.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
VOICE_AGENT_DIR = PROJECT_ROOT / "voice-agent"

# project root 의 .env → voice-agent/.env 순으로 찾는다.
for candidate in (PROJECT_ROOT / ".env", VOICE_AGENT_DIR / ".env"):
    if candidate.exists():
        load_dotenv(candidate)
        break


def _bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "y", "on")


@dataclass(frozen=True)
class LiveKitConfig:
    url: str
    api_key: str
    api_secret: str
    room_name: str

    @property
    def is_configured(self) -> bool:
        """LiveKit Cloud/self-host 에 접속할 자격이 갖춰졌는지."""
        return bool(self.url and self.api_key and self.api_secret) and not (
            self.api_key == "devkey" and self.api_secret == "secret"
        )


@dataclass(frozen=True)
class ModelConfig:
    llm_model: str
    use_realtime_llm: bool
    stt_model: str
    stt_language: str
    tts_model: str
    tts_voice_ko: str
    tts_language: str
    has_openai: bool
    has_deepgram: bool
    has_cartesia: bool
    # OpenRouter 같은 OpenAI 호환 엔드포인트 오버라이드.
    # 비어 있으면 지금까지처럼 OpenAI/LiveKit inference 를 그대로 쓴다.
    llm_base_url: str = ""
    llm_api_key: str = ""


@dataclass(frozen=True)
class QuantDingerConfig:
    enabled: bool
    base_url: str
    agent_token: str
    mcp_transport: str
    mcp_url: str
    # quantdinger-mcp 리스너 자체의 bearer 토큰 (non-loopback 바인딩 시 필수).
    # Agent Gateway 토큰과 반드시 달라야 한다.
    mcp_auth_token: str = ""
    timeout_s: float = 30.0
    # voice-strategy 토큰 (R+W+B). PHASE 3 에서 사용. 비어 있으면 전략 기능 비활성.
    strategy_token: str = ""
    # voice-paper 토큰 (paper_only=true). PHASE 4 에서 사용.
    paper_token: str = ""

    @property
    def is_ready(self) -> bool:
        """조회 전용 연결에 필요한 최소 조건."""
        return bool(self.enabled and self.agent_token and self.mcp_url)

    @property
    def strategy_ready(self) -> bool:
        """전략 생성/백테스트(PHASE 3)에 필요한 최소 조건."""
        return bool(self.enabled and self.strategy_token)


@dataclass(frozen=True)
class ChatServerConfig:
    host: str
    port: int
    cors_origins: list[str]
    dev_secret: str


@dataclass(frozen=True)
class StrategyConfig:
    """PHASE 3 전략 생성 설정."""

    enabled: bool
    llm_model: str
    max_compile_attempts: int
    smoke_days: int
    full_days: int
    smokes_capital: float


@dataclass(frozen=True)
class PaperConfig:
    """PHASE 4 모의매매 설정."""

    enabled: bool
    allowed_symbols: list[str]
    max_order_notional: float
    max_daily_notional: float
    max_position_qty_per_symbol: float


@dataclass(frozen=True)
class Settings:
    livekit: LiveKitConfig
    models: ModelConfig
    quantdinger: QuantDingerConfig
    chat: ChatServerConfig
    strategy: StrategyConfig
    paper: PaperConfig
    log_level: str


def load_settings() -> Settings:
    livekit = LiveKitConfig(
        url=os.getenv("LIVEKIT_URL", "ws://127.0.0.1:7880"),
        api_key=os.getenv("LIVEKIT_API_KEY", "devkey"),
        api_secret=os.getenv("LIVEKIT_API_SECRET", "secret"),
        room_name=os.getenv("AGENT_ROOM_NAME", "trading-agent-dev"),
    )
    models = ModelConfig(
        llm_model=os.getenv("LLM_MODEL", "openai/gpt-4.1-mini"),
        use_realtime_llm=_bool("USE_REALTIME_LLM", False),
        stt_model=os.getenv("STT_MODEL", "deepgram/nova-3"),
        stt_language=os.getenv("STT_LANGUAGE", "multi"),
        tts_model=os.getenv("TTS_MODEL", "cartesia/sonic-3"),
        tts_voice_ko=os.getenv("TTS_VOICE_KO", ""),
        tts_language=os.getenv("TTS_LANGUAGE", "ko"),
        has_openai=bool(os.getenv("OPENAI_API_KEY") or os.getenv("OPENROUTER_API_KEY")),
        has_deepgram=bool(os.getenv("DEEPGRAM_API_KEY")),
        has_cartesia=bool(os.getenv("CARTESIA_API_KEY")),
        # OPENROUTER_API_KEY 가 있으면 OpenRouter 를 기본 OpenAI 호환 엔드포인트로 쓴다.
        # LLM_BASE_URL 로 다른 엔드포인트를 직접 지정할 수도 있다.
        llm_base_url=os.getenv("LLM_BASE_URL")
        or ("https://openrouter.ai/api/v1" if os.getenv("OPENROUTER_API_KEY") else ""),
        llm_api_key=os.getenv("LLM_API_KEY") or os.getenv("OPENROUTER_API_KEY", ""),
    )
    quantdinger = QuantDingerConfig(
        enabled=_bool("QUANTDINGER_ENABLED", False),
        base_url=os.getenv("QUANTDINGER_BASE_URL", "http://127.0.0.1:8888"),
        agent_token=os.getenv("QUANTDINGER_AGENT_TOKEN", ""),
        # 의존성 충돌로 stdio 불가 → streamable_http 기본. (docs/phase-2-mcp.md §1)
        mcp_transport=os.getenv("QUANTDINGER_MCP_TRANSPORT", "streamable_http"),
        mcp_url=os.getenv("QUANTDINGER_MCP_URL", "http://127.0.0.1:7800/mcp"),
        mcp_auth_token=os.getenv("QUANTDINGER_MCP_AUTH_TOKEN", ""),
        timeout_s=float(os.getenv("QUANTDINGER_TIMEOUT_S", "30")),
        strategy_token=os.getenv("QUANTDINGER_STRATEGY_TOKEN", ""),
        paper_token=os.getenv("QUANTDINGER_PAPER_TOKEN", ""),
    )
    chat = ChatServerConfig(
        host=os.getenv("CHAT_SERVER_HOST", "127.0.0.1"),
        port=int(os.getenv("CHAT_SERVER_PORT", "8000")),
        cors_origins=[
            o.strip()
            for o in os.getenv(
                "CHAT_CORS_ORIGINS",
                # 개발 기본값: H5 테스트 클라이언트를 흔한 포트에서 열 수 있게 한다.
                "http://127.0.0.1:8080,http://localhost:8080,"
                "http://127.0.0.1:8137,http://localhost:8137,"
                "http://127.0.0.1:5173,http://localhost:5173",
            ).split(",")
            if o.strip()
        ],
        dev_secret=os.getenv("DEV_TOKEN_SERVER_SECRET", "change-me-in-production"),
    )
    strategy = StrategyConfig(
        enabled=_bool("STRATEGY_ENABLED", False),
        llm_model=os.getenv("STRATEGY_LLM_MODEL", os.getenv("LLM_MODEL", "openai/gpt-4.1-mini")),
        max_compile_attempts=int(os.getenv("STRATEGY_MAX_COMPILE_ATTEMPTS", "3")),
        smoke_days=int(os.getenv("STRATEGY_SMOKE_DAYS", "90")),
        full_days=int(os.getenv("STRATEGY_FULL_DAYS", "730")),
        smokes_capital=float(os.getenv("STRATEGY_SMOKE_CAPITAL", "10000")),
    )
    paper = PaperConfig(
        enabled=_bool("PAPER_ENABLED", False),
        allowed_symbols=[
            s.strip().upper()
            for s in os.getenv("PAPER_ALLOWED_SYMBOLS", "TSLA,NVDA,AAPL").split(",")
            if s.strip()
        ],
        max_order_notional=float(os.getenv("PAPER_MAX_ORDER_NOTIONAL", "5000")),
        max_daily_notional=float(os.getenv("PAPER_MAX_DAILY_NOTIONAL", "20000")),
        max_position_qty_per_symbol=float(os.getenv("PAPER_MAX_POSITION_QTY", "100")),
    )
    return Settings(
        livekit=livekit,
        models=models,
        quantdinger=quantdinger,
        chat=chat,
        strategy=strategy,
        paper=paper,
        log_level=os.getenv("LOG_LEVEL", "INFO"),
    )


def configure_logging(level: str | None = None) -> None:
    logging.basicConfig(
        level=getattr(logging, (level or os.getenv("LOG_LEVEL", "INFO")).upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s :: %(message)s",
    )
