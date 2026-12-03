"""AI Trading Agent V1.2 — LiveKit 음성 에이전트 (PHASE 1).

이 단계의 범위:
  - 스마트폰에서 한국어 음성으로 대화 (LiveKit Agents)
  - 한국어 긴급 정지 명령을 LLM 이전에 최우선 차단 (Kill Switch)
  - QuantDinger MCP 연결 (PHASE 2 준비, 환경변수로 on/off)
  - 주문 기능은 없음

실행:
  python agent.py console     # 터미널에서 로컬 오디오로 테스트 (LiveKit 서버 불필요)
  python agent.py dev         # LiveKit 서버에 연결, 핫 리로드
  python agent.py start       # 프로덕션

API 기준: livekit-agents 1.9.1 (본 저장소에서 직접 설치/검증)
"""

from __future__ import annotations

import logging
import sys
from datetime import datetime
from pathlib import Path

from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    JobContext,
    TurnHandlingOptions,
    cli,
    function_tool,
    inference,
    metrics,
    room_io,
)
from livekit.agents.llm import ChatContext, ChatMessage

# 프로젝트 루트(config/)를 import 경로에 추가
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.settings import Settings, configure_logging, load_settings  # noqa: E402
from kill_switch import get_kill_switch  # noqa: E402  (같은 디렉터리)

try:
    from strategy_agent.factory import build_strategy_flow  # noqa: E402
except ImportError:  # strategy-agent 미설치 환경
    build_strategy_flow = None  # type: ignore[assignment]

try:
    from paper_trading.factory import build_paper_flow  # noqa: E402
except ImportError:  # paper_trading 미설치 환경
    build_paper_flow = None  # type: ignore[assignment]

logger = logging.getLogger("voice-agent")

INSTRUCTIONS_PATH = Path(__file__).resolve().parent / "instructions" / "ko.md"


def load_instructions() -> str:
    """한국어 시스템 지시문을 읽고 오늘 날짜를 주입한다."""
    template = INSTRUCTIONS_PATH.read_text(encoding="utf-8")
    today = datetime.now().strftime("%Y년 %m월 %d일 %A")
    return template.replace("{today}", today)


# ─────────────────────────────────────────────────────────────
# MCP (QuantDinger) — PHASE 2: 조회 전용 연결
# ─────────────────────────────────────────────────────────────
def build_mcp_servers(settings: Settings):
    """QuantDinger MCP toolset 을 만든다. 비활성이면 빈 리스트.

    실제 도구 이름/allowlist 는 config/agent-tokens.yaml 이 단일 진실 공급원이며,
    integrations/quantdinger/client.py 가 그것을 읽어 LiveKit MCP toolset 으로 변환한다.
    """
    if not settings.quantdinger.is_ready:
        return []

    try:
        from integrations.quantdinger.client import build_readonly_mcp_toolset
    except ImportError as exc:  # pragma: no cover - 배포 경로 문제
        logger.error("QuantDinger 통합 모듈 로드 실패: %s", exc)
        return []

    return build_readonly_mcp_toolset(
        base_url=settings.quantdinger.base_url,
        agent_token=settings.quantdinger.agent_token,
        mcp_url=settings.quantdinger.mcp_url,
        mcp_auth_token=settings.quantdinger.mcp_auth_token,
        transport=settings.quantdinger.mcp_transport,
        timeout=settings.quantdinger.timeout_s,
    )


# ─────────────────────────────────────────────────────────────
# 에이전트
# ─────────────────────────────────────────────────────────────
class TradingAssistant(Agent):
    """한국어 트레이딩 비서.

    LLM 이 응답하기 전(on_user_turn_completed)에 긴급 정지 명령을 검사한다.
    → Kill Switch 는 LLM 판단에 의존하지 않고 결정적으로 동작한다.
    """

    def __init__(self, settings: Settings, strategy_flow=None, paper_flow=None) -> None:
        super().__init__(instructions=load_instructions())
        self._settings = settings
        self._kill_switch = get_kill_switch()
        self._strategy_flow = strategy_flow
        self._strategy_session_id = f"voice-{id(self)}"
        self._paper_flow = paper_flow
        self._paper_session_id = f"paper-{id(self)}"

    async def on_enter(self) -> None:
        self.session.generate_reply(
            instructions="한국어로 짧게 인사하고, 무엇을 도와줄 수 있는지 물어보세요."
        )

    async def on_user_turn_completed(
        self, turn_ctx: ChatContext, new_message: ChatMessage
    ) -> None:
        text = (new_message.text_content or "").strip()
        if not text:
            return

        # ── Kill Switch: 일반 대화 흐름을 무시하고 최우선 처리 (V1.2 §7)
        # 해제 명령을 먼저 검사한다. ("긴급 정지 해제" 가 정지로 오인되지 않도록)
        if self._kill_switch.is_active and any(k in text for k in ("해제", "풀어", "재개")):
            self._kill_switch.deactivate(source="voice")
            self.session.say("긴급 정지 상태를 해제했습니다.")
            new_message.content = []  # type: ignore[assignment]
            return

        if self._kill_switch.detect(text, source="voice"):
            logger.warning("긴급 정지 명령 감지: %r", text)
            # PHASE 1: 거래가 없으므로 정지할 주문이 없다고 안내.
            self.session.say(
                "긴급 정지 명령을 접수했습니다. 신규 주문을 모두 차단했습니다. "
                "해제하려면 긴급 정지 해제라고 말씀해 주세요."
            )
            # LLM 이 이 발화에 추가로 응답하지 않도록 메시지를 소비 처리한다.
            new_message.content = []  # type: ignore[assignment]
            return

    # ── 도구: PHASE 1 은 정보성 도구만. 주문/조회 실행 도구 없음. ──
    @function_tool
    async def get_current_time(self) -> str:
        """현재 한국 시간을 알려준다. 사용자가 오늘이 언제인지, 지금 몇 시인지 물을 때 사용한다."""
        now = datetime.now()
        return now.strftime("%Y년 %m월 %d일 %A %H시 %M분")

    # ── PHASE 3: 전략 생성/백테스트 도구 ──────────────────
    @function_tool
    async def describe_strategy(self, description: str) -> str:
        """사용자가 말한 투자 전략 아이디어를 코드로 만들고 컴파일 검증까지 수행한다.
        사용자가 '이런 전략 만들어줘', '이동평균 전략 짜줘' 처럼 전략 생성을 요청할 때 쓴다.
        아직 백테스트는 실행하지 않는다. 결과를 사용자에게 확인받아야 한다.

        Args:
            description: 사용자가 말한 전략 설명 (한국어 그대로)
        """
        if self._strategy_flow is None:
            return "죄송해요, 전략 생성 기능이 아직 설정되지 않았습니다."
        if self._kill_switch.is_active:
            return "긴급 정지 상태에서는 전략을 만들 수 없습니다."
        return self._strategy_flow.handle_text(self._strategy_session_id, description)

    @function_tool
    async def approve_strategy_step(self, answer: str) -> str:
        """전략 워크플로우의 현재 단계를 승인하거나 거절한다.
        사용자가 '응', '승인', '진행해', '좋아' 등으로 동의하거나,
        '아니', '취소' 등으로 거절할 때 호출한다.

        Args:
            answer: 사용자의 승인/거절 발화 (한국어 그대로)
        """
        if self._strategy_flow is None:
            return "죄송해요, 전략 기능이 설정되지 않았습니다."
        if self._kill_switch.is_active:
            return "긴급 정지 상태에서는 진행할 수 없습니다."
        return self._strategy_flow.handle_text(self._strategy_session_id, answer)

    @function_tool
    async def strategy_status(self) -> str:
        """현재 전략 생성 진행 상태를 알려준다."""
        if self._strategy_flow is None:
            return "전략 기능이 설정되지 않았습니다."
        st = self._strategy_flow.state(self._strategy_session_id)
        stage_ko = {
            "idle": "대기 중",
            "proposed": "컴파일 완료, 시험 백테스트 승인 대기",
            "smoke_done": "시험 백테스트 완료, 정식 백테스트 승인 대기",
            "full_done": "정식 백테스트 완료, 저장 승인 대기",
            "saved": "저장 완료",
            "cancelled": "취소됨",
        }.get(st["stage"], st["stage"])
        return f"현재 단계는 {stage_ko} 입니다."

    # ── PHASE 4: 모의매매 도구 ────────────────────────────
    @function_tool
    async def propose_paper_order(
        self, symbol: str, side: str, qty: float
    ) -> str:
        """모의매매(paper trading) 주문을 제안한다. 실제 주문이 아니며 승인 후에도 모의로만 체결된다.
        사용자가 '테슬라 1주 매수해줘', '엔비디아 2주 사볼래' 처럼 매매를 요청할 때 쓴다.
        이 도구는 주문을 바로 실행하지 않고, 안전 검사 후 사용자에게 승인을 요청한다.

        Args:
            symbol: 종목 티커 (예: TSLA, NVDA, AAPL)
            side: buy 또는 sell
            qty: 수량 (주식 수)
        """
        if self._paper_flow is None:
            return "죄송해요, 모의매매 기능이 아직 설정되지 않았습니다."
        if self._kill_switch.is_active:
            return "긴급 정지 상태에서는 주문을 제안할 수 없습니다."
        return self._paper_flow.propose(
            self._paper_session_id, symbol=symbol, side=side, qty=float(qty)
        )

    @function_tool
    async def respond_paper_order(self, answer: str) -> str:
        """모의매매 주문 제안에 대한 사용자의 승인/거절을 처리한다.
        사용자가 '승인', '응', '좋아', '실행해' 또는 '아니', '취소', '하지마' 라고 할 때 호출한다.

        Args:
            answer: 사용자의 발화 (한국어 그대로)
        """
        if self._paper_flow is None:
            return "죄송해요, 모의매매 기능이 설정되지 않았습니다."
        if self._kill_switch.is_active:
            return "긴급 정지 상태에서는 주문을 실행할 수 없습니다."
        return self._paper_flow.respond(self._paper_session_id, answer)

    @function_tool
    async def paper_positions(self) -> str:
        """모의매매 계좌의 보유 종목과 실현 손익을 알려준다."""
        if self._paper_flow is None:
            return "모의매매 기능이 설정되지 않았습니다."
        return self._paper_flow.positions_text()

    @function_tool
    async def report_capabilities(self) -> str:
        """현재 이 비서가 할 수 있는 일과 할 수 없는 일을 안내한다.
        사용자가 '뭘 할 수 있어', '주문할 수 있어' 등을 물을 때 사용한다."""
        return (
            "한국어 대화, 조회, 전략 백테스트, 모의매매가 가능합니다. "
            "모의매매는 실제 돈이 오가지 않으며, 실거래는 아직 비활성입니다."
        )


# ─────────────────────────────────────────────────────────────
# 서버 / 엔트리포인트
# ─────────────────────────────────────────────────────────────
server = AgentServer()


def _build_stt(settings: Settings):
    return inference.STT(
        settings.models.stt_model,
        language=settings.models.stt_language,
    )


def _build_llm(settings: Settings):
    if settings.models.use_realtime_llm:
        # 실시간 모델: 턴 감지/barge-in 을 모델이 직접 처리한다.
        from livekit.plugins import openai as lk_openai

        kwargs = {}
        if settings.models.llm_base_url:
            kwargs["base_url"] = settings.models.llm_base_url
        if settings.models.llm_api_key:
            kwargs["api_key"] = settings.models.llm_api_key
        return lk_openai.realtime.RealtimeModel(
            model=settings.models.llm_model.split("/", 1)[-1],
            voice="alloy",
            **kwargs,
        )
    # OPENROUTER_API_KEY / LLM_BASE_URL 이 설정되어 있으면 그 엔드포인트로 호출한다.
    # inference 게이트웨이는 LiveKit 클라우드 키를 전제로 하므로, 사용자가 가진
    # OpenAI 호환 키로도 음성 대화가 되도록 base_url/api_key 를 그대로 넘긴다.
    if settings.models.llm_base_url or settings.models.llm_api_key:
        from livekit.plugins import openai as lk_openai

        return lk_openai.LLM(
            model=settings.models.llm_model.split("/", 1)[-1],
            base_url=settings.models.llm_base_url or None,
            api_key=settings.models.llm_api_key or None,
        )
    return inference.LLM(settings.models.llm_model)


def _build_tts(settings: Settings):
    kwargs = {"language": settings.models.tts_language}
    if settings.models.tts_voice_ko:
        kwargs["voice"] = settings.models.tts_voice_ko
    return inference.TTS(settings.models.tts_model, **kwargs)


@server.rtc_session()
async def entrypoint(ctx: JobContext) -> None:
    settings = load_settings()
    configure_logging(settings.log_level)

    ctx.log_context_fields = {"room": ctx.room.name}
    logger.info(
        "세션 시작 room=%s llm=%s stt=%s tts=%s",
        ctx.room.name,
        settings.models.llm_model,
        settings.models.stt_model,
        settings.models.tts_model,
    )

    mcp_servers = build_mcp_servers(settings)
    if mcp_servers:
        logger.info("QuantDinger MCP 연결 활성 (readonly)")
    else:
        logger.info("QuantDinger MCP 비활성 (PHASE 1 기본값)")

    session = AgentSession(
        stt=_build_stt(settings),
        llm=_build_llm(settings),
        tts=_build_tts(settings),
        mcp_servers=mcp_servers,
        turn_handling=TurnHandlingOptions(
            interruption={
                "resume_false_interruption": True,
                "false_interruption_timeout": 1.0,
            },
            preemptive_generation={"enabled": True, "max_retries": 3},
        ),
        aec_warmup_duration=3.0,
        tts_text_transforms=["filter_emoji", "filter_markdown"],
    )

    @session.on("metrics_collected")
    def _on_metrics(ev: metrics.MetricsCollectedEvent) -> None:
        metrics.log_metrics(ev.metrics)

    async def _log_usage() -> None:
        logger.info("세션 사용량: %s", session.usage)

    ctx.add_shutdown_callback(_log_usage)

    paper_flow = None
    if build_paper_flow is not None:
        try:
            paper_flow = build_paper_flow(
                settings, kill_switch_active=lambda: get_kill_switch().is_active
            )
        except Exception as exc:  # 설정 오류가 세션을 죽이지 않게
            logger.warning("모의매매 초기화 실패: %s", exc)

    strategy_flow = None
    if build_strategy_flow is not None:
        try:
            strategy_flow = build_strategy_flow(settings)
        except Exception as exc:  # 설정 오류가 세션을 죽이지 않게
            logger.warning("전략 기능 초기화 실패: %s", exc)

    await session.start(
        agent=TradingAssistant(
            settings, strategy_flow=strategy_flow, paper_flow=paper_flow
        ),
        room=ctx.room,
        room_options=room_io.RoomOptions(audio_input=room_io.AudioInputOptions()),
    )


if __name__ == "__main__":
    cli.run_app(server)
