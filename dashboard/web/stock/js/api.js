// API 클라이언트 — 백엔드(chat_server / token_server)와 통신한다.
//
// 설계 원칙:
//  - 백엔드가 응답하지 않아도 UI 가 깨지지 않는다 (데모/오프라인 모드로 폴백).
//  - 브로커/Agent 토큰은 절대 프론트엔드에 두지 않는다. 여기서는 우리 서버만 호출한다.

const ORIGIN = location.origin;

export const config = {
  // 같은 도메인이면 /api, 로컬 개발이면 직접 포트를 쓴다.
  apiBase:
    localStorage.getItem('apiBase') ||
    (location.hostname === 'localhost' || location.hostname === '127.0.0.1'
      ? 'http://127.0.0.1:8000'
      : '/api'),
  tokenBase:
    localStorage.getItem('tokenBase') ||
    (location.hostname === 'localhost' || location.hostname === '127.0.0.1'
      ? 'http://127.0.0.1:8001'
      : '/api-token'),
  devSecret: localStorage.getItem('devSecret') || '',
  // moltis 에이전트 gateway 주소. 비어 있으면 기존 백엔드 채팅을 쓴다.
  // 운영: 같은 도메인의 /agent 리버스 프록시. 로컬: http://127.0.0.1:52745
  agentBase:
    localStorage.getItem('agentBase') ||
    (location.hostname === 'localhost' || location.hostname === '127.0.0.1'
      ? 'http://127.0.0.1:52745'
      : ''),
};

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

async function request(path, options = {}, base = config.apiBase) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), options.timeout ?? 20000);
  try {
    const res = await fetch(`${base}${path}`, {
      ...options,
      signal: controller.signal,
      headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    });
    if (!res.ok) {
      let detail = res.statusText;
      try {
        const j = await res.json();
        detail = j.detail || j.error || j.message || detail;
      } catch { /* text 응답 */ }
      throw new ApiError(String(detail), res.status);
    }
    return res.status === 204 ? null : await res.json();
  } catch (err) {
    if (err.name === 'AbortError') throw new ApiError('요청 시간이 초과되었습니다', 408);
    if (err instanceof ApiError) throw err;
    throw new ApiError(err.message || '서버에 연결할 수 없습니다', 0);
  } finally {
    clearTimeout(timer);
  }
}

// ── 백엔드 API ────────────────────────────────────────────
export const api = {
  health: () => request('/health', { timeout: 5000 }),

  chat: (text, sessionId) =>
    request('/chat', {
      method: 'POST',
      body: JSON.stringify({ text, session_id: sessionId }),
      timeout: 60000,
    }),

  resetSession: (sessionId) =>
    request(`/session/${encodeURIComponent(sessionId)}`, { method: 'DELETE' }),

  livekitToken: (ttl = 3600) =>
    request(
      '/token',
      {
        method: 'POST',
        body: JSON.stringify({ ttl_seconds: ttl }),
        headers: config.devSecret ? { 'X-Dev-Secret': config.devSecret } : {},
        timeout: 10000,
      },
      config.tokenBase,
    ),
};

// ── 데모 데이터 (백엔드 없이 UI 확인용) ────────────────────
// 명확히 '예시 데이터'로 표시되며, 실제 조회로 오해되지 않게 UI 가 배지를 띄운다.
export const demo = {
  quotes: [
    { symbol: 'TSLA', name: 'Tesla', price: 424.59, change: -2.31, changePct: -0.54 },
    { symbol: 'NVDA', name: 'NVIDIA', price: 151.72, change: 1.84, changePct: 1.23 },
    { symbol: 'AAPL', name: 'Apple', price: 241.05, change: 0.62, changePct: 0.26 },
  ],
  positions: [
    { symbol: 'TSLA', qty: 1, avgPrice: 424.59, price: 424.59 },
    { symbol: 'NVDA', qty: 2, avgPrice: 148.9, price: 151.72 },
  ],
  orders: [
    { side: 'buy', symbol: 'NVDA', qty: 2, price: 151.72, status: 'filled', ts: '10:42' },
    { side: 'buy', symbol: 'TSLA', qty: 1, price: 424.59, status: 'filled', ts: '10:18' },
    { side: 'buy', symbol: 'ZZZZZ', qty: 1, price: null, status: 'rejected', ts: '09:55' },
  ],
  strategies: [
    { name: 'TSLA 20일선 추세', status: '승인됨', returnPct: -7.19, mdd: -22.86, trades: 35, winRate: 37.1 },
    { name: 'NVDA 모멘텀', status: '백테스트 완료', returnPct: 12.4, mdd: -8.2, trades: 22, winRate: 45.5 },
    { name: 'AAPL 평균회귀', status: '초안', returnPct: null, mdd: null, trades: null, winRate: null },
  ],
};
