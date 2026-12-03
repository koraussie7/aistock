// moltis 에이전트 클라이언트 — GraphQL over WebSocket.
//
// 왜 WebSocket 인가:
//   HTTP 의 `chat.send` 는 bool 만 돌려주고, `chat.history` 는 user 메시지만 남긴다.
//   assistant 답변은 `chatEvent` subscription 으로만 흘러나온다. 따라서
//   (1) /graphql 에 graphql-transport-ws 로 접속해 구독하고,
//   (2) 같은 세션 키로 send 를 호출한 뒤,
//   (3) 오는 이벤트에서 답변 텍스트를 모은다.
//
// stock 대시보드는 iframe 을 쓸 수 없다(moltis 의 CSP frame-ancestors 'none').
// 이 모듈이 그 대신 에이전트와 대화한다.
//
// baseUrl 은 moltis gateway 의 **같은 오리진 경로**여야 한다(예: '/agent').
// moltis 는 CORS 를 same-origin 으로만 허용하므로 브라우저에서 다른 오리진으로는 못 부른다.

export class MoltisAgent {
  /**
   * @param {object} opts
   * @param {string} opts.baseUrl    같은 오리진의 gateway 경로 (예: '/agent')
   * @param {string} [opts.sessionKey]
   */
  constructor(opts) {
    this.baseUrl = (opts.baseUrl || '').replace(/\/$/, '');
    this.sessionKey = opts.sessionKey || `stock-${Date.now().toString(36)}`;
  }

  // 같은 오리진 경로를 ws:// 또는 wss:// 로 바꾼다.
  // HTTP(/graphql)와 WebSocket(/graphql-ws)을 프록시에서 분리하는 편이
  // nginx 설정이 단순해진다(업그레이드 블록을 따로 둔다).
  wsUrl() {
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    return `${proto}://${location.host}${this.baseUrl}/graphql-ws`;
  }

  gql(query) {
    return fetch(`${this.baseUrl}/graphql`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query }),
    }).then(async (res) => {
      if (!res.ok) {
        if (res.status === 401 || res.status === 403) throw new Error('AI 에이전트 인증이 필요합니다.');
        throw new Error(`AI 에이전트 응답 오류 (${res.status})`);
      }
      const body = await res.json();
      if (body.errors?.length) throw new Error(body.errors[0].message || 'AI 에이전트 요청이 실패했습니다.');
      return body.data;
    });
  }

  /**
   * 메시지를 보내고 에이전트의 최종 답변을 돌려준다.
   * @param {string} text
   * @param {object} [opts]
   * @param {(delta: string) => void} [opts.onDelta] 스트리밍 조각 콜백(선택)
   */
  async send(text, { timeoutMs = 120000, onDelta } = {}) {
    const key = this.sessionKey;
    const reply = await this.#subscribeAndSend(text, key, { timeoutMs, onDelta });
    return { reply };
  }

  #subscribeAndSend(text, key, { timeoutMs, onDelta }) {
    return new Promise((resolve, reject) => {
      let ws;
      try {
        ws = new WebSocket(this.wsUrl(), 'graphql-transport-ws');
      } catch {
        reject(new Error('AI 에이전트에 연결할 수 없습니다.'));
        return;
      }

      let acc = '';
      let done = false;
      // 마지막 이벤트 후 이만큼 조용하면 끝난 것으로 본다.
      // (완료 신호가 상태마다 달라서 — thinking_done, done, 없음 — 시간으로 보완한다)
      const QUIET_MS = 2500;
      let quiet = null;
      let hardTimer = null;

      const cleanup = () => {
        clearTimeout(quiet); clearTimeout(hardTimer);
        try { ws.close(); } catch { /* 이미 닫힘 */ }
      };
      const finish = () => {
        if (done) return;
        done = true; cleanup();
        if (!acc.trim()) reject(new Error('AI 응답이 비어 있습니다.'));
        else resolve(acc.trim());
      };

      const armQuiet = () => {
        clearTimeout(quiet);
        if (acc.trim()) quiet = setTimeout(finish, QUIET_MS);
      };

      hardTimer = setTimeout(() => {
        if (acc.trim()) finish();
        else { done = true; cleanup(); reject(new Error('AI 응답이 시간 안에 오지 않았습니다.')); }
      }, timeoutMs);

      ws.onopen = () => ws.send(JSON.stringify({ type: 'connection_init', payload: {} }));

      ws.onmessage = (ev) => {
        let m;
        try { m = JSON.parse(ev.data); } catch { return; }

        if (m.type === 'connection_ack') {
          ws.send(JSON.stringify({
            id: '1', type: 'subscribe',
            payload: { query: `subscription { chatEvent(sessionKey: ${JSON.stringify(key)}) { data } }` },
          }));
          // 구독이 등록된 뒤에 보낸다(이벤트 유실 방지).
          setTimeout(() => {
            this.gql(`mutation { chat { send(message: ${JSON.stringify(text)}, sessionKey: ${JSON.stringify(key)}) { ok } } }`)
              .catch((err) => { cleanup(); reject(err); });
          }, 150);
          return;
        }
        if (m.type === 'error') { cleanup(); reject(new Error('AI 에이전트 구독이 실패했습니다.')); return; }
        if (m.type !== 'next') return;

        const d = m.payload?.data?.chatEvent?.data;
        if (!d) return;

        // 실제 이벤트 시퀀스:
        //   user_message -> iteration -> thinking -> delta* -> thinking_done -> ...
        // 답변 본문은 state:'delta' 의 text 조각으로만 온다.
        if (d.state === 'delta' && typeof d.text === 'string') {
          acc += d.text;
          onDelta?.(d.text);
          armQuiet();
        } else if (d.state === 'final' || d.state === 'done' || d.state === 'complete') {
          if (typeof d.text === 'string' && d.text.trim()) acc = d.text;
          finish();
        } else if (d.state === 'error') {
          cleanup();
          reject(new Error(d.message || 'AI 응답을 생성하지 못했습니다.'));
        }
      };

      ws.onerror = () => { cleanup(); reject(new Error('AI 에이전트에 연결할 수 없습니다.')); };
      ws.onclose = () => { if (!done && acc.trim()) finish(); };
    });
  }

  reset() {
    this.sessionKey = `stock-${Date.now().toString(36)}`;
  }
}
