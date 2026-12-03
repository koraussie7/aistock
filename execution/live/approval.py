"""PHASE 8 — 건별 실거래 승인 관리.

핵심 규칙:
  - 승인은 **1회용**이다. 한 번 승인된 요청은 재사용할 수 없다.
  - 승인 문구("실거래 승인")와 정확히 일치해야 한다.
  - 승인은 요청 내용(종목/수량/금액)과 바인딩된다.
    → 승인한 뒤 내용을 바꿔 제출하면 거부된다.
  - 승인에는 짧은 유효시간(TTL)이 있다 (기본 120초).
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class LiveApproval:
    """건별 승인 레코드."""

    approval_id: str
    request_id: str
    symbol: str
    side: str
    qty: float
    notional: float
    phrase: str
    created_at: float
    expires_at: float
    consumed: bool = False
    audit: list[dict[str, Any]] = field(default_factory=list)

    @property
    def expired(self) -> bool:
        return time.time() > self.expires_at


class LiveApprovalRegistry:
    """메모리 기반 승인 저장소.

    PHASE 8 범위에서는 프로세스 메모리에 둔다.
    (승인은 사용자가 화면/음성에서 방금 한 행동이므로 단기 수명이면 충분하다)
    """

    def __init__(self, *, ttl_s: float = 120.0):
        self._ttl = ttl_s
        self._by_request: dict[str, LiveApproval] = {}
        self._lock = threading.Lock()

    def request(
        self,
        *,
        request_id: str,
        symbol: str,
        side: str,
        qty: float,
        notional: float,
    ) -> str:
        """승인 대기 요청을 만든다. 아직 승인된 것은 아니다."""
        aid = f"appr-{uuid.uuid4().hex[:12]}"
        now = time.time()
        with self._lock:
            self._by_request[request_id] = LiveApproval(
                approval_id=aid,
                request_id=request_id,
                symbol=symbol.upper(),
                side=side.lower(),
                qty=float(qty),
                notional=float(notional),
                phrase="",
                created_at=now,
                expires_at=now + self._ttl,
            )
        logger.info("실거래 승인 요청 생성: %s %s %s x%s", aid, symbol, side, qty)
        return aid

    def approve(self, request_id: str, phrase: str, *, expected_phrase: str) -> tuple[bool, str]:
        """사용자 문구로 승인한다. 문구가 정확히 일치해야 한다."""
        with self._lock:
            rec = self._by_request.get(request_id)
            if rec is None:
                return False, "승인 대기 중인 요청이 없습니다"
            if rec.consumed:
                return False, "이미 사용된 승인입니다"
            if rec.expired:
                return False, "승인 유효시간이 지났습니다. 다시 요청해 주세요"
            # 정확히 일치 (앞뒤 공백만 허용, 유사 표현 불가)
            if phrase.strip() != expected_phrase:
                rec.audit.append({"ts": time.time(), "event": "phrase_mismatch",
                                  "given": phrase[:50]})
                logger.warning("실거래 승인 문구 불일치: %r", phrase[:50])
                return False, f"승인 문구가 맞지 않습니다. '{expected_phrase}' 라고 정확히 말해 주세요"

            rec.phrase = phrase.strip()
            rec.audit.append({"ts": time.time(), "event": "approved"})
            logger.warning("실거래 승인됨: %s %s %s x%s",
                           rec.approval_id, rec.symbol, rec.side, rec.qty)
            return True, "승인되었습니다"

    def consume(
        self, request_id: str, *, symbol: str, side: str, qty: float
    ) -> tuple[bool, str]:
        """승인을 소비한다. 승인 내용과 요청 내용이 일치해야 한다."""
        with self._lock:
            rec = self._by_request.get(request_id)
            if rec is None:
                return False, "승인 기록이 없습니다"
            if rec.consumed:
                return False, "이미 사용된 승인입니다 (재사용 불가)"
            if rec.expired:
                return False, "승인 유효시간이 지났습니다"
            if not rec.phrase:
                return False, "승인되지 않은 요청입니다"
            if rec.symbol != symbol.upper() or rec.side != side.lower() or abs(rec.qty - float(qty)) > 1e-9:
                rec.audit.append({"ts": time.time(), "event": "content_mismatch"})
                return False, (
                    "승인한 주문 내용과 실제 주문이 다릅니다 "
                    f"(승인: {rec.symbol} {rec.side} {rec.qty:g} / 요청: {symbol} {side} {qty:g})"
                )
            rec.consumed = True
            rec.audit.append({"ts": time.time(), "event": "consumed"})
            return True, "승인 확인 완료"

    def get(self, request_id: str) -> LiveApproval | None:
        with self._lock:
            return self._by_request.get(request_id)

    def purge_expired(self) -> int:
        now = time.time()
        with self._lock:
            stale = [k for k, v in self._by_request.items() if v.expires_at < now - 3600]
            for k in stale:
                del self._by_request[k]
        return len(stale)
