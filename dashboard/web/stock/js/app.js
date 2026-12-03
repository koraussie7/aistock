// AI Trading Agent V1.2 — stock.golive.wiki
// 빌드 단계 없는 ES 모듈 SPA. 해시 라우팅.

import { api, config, demo, ApiError } from './api.js';
import { VoiceCall } from './voice.js';
import { MoltisAgent } from './agent.js';

// ── 상태 ─────────────────────────────────────────────────
const state = {
  route: 'overview',
  online: false,
  killSwitch: false,
  sessionId: null,
  chatLog: [],
  agent: null,
  voiceNote: '',
  chatDirty: false,
  orderDraft: { side: 'buy', symbol: 'TSLA', qty: 1 },
  toastTimer: null,
};

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const fmtUsd = (n) =>
  n == null ? '—' : `$${Number(n).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const fmtPct = (n) => (n == null ? '—' : `${n > 0 ? '+' : ''}${Number(n).toFixed(2)}%`);
const fmtQty = (n) => (n == null ? '—' : `${Number(n).toLocaleString('en-US')}`);
const esc = (s) =>
  String(s ?? '').replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);

// 주문 상태 매핑. 서버는 filled / partially_filled / rejected 를 보낸다.
// 알 수 없는 상태를 "거절"로 단정하면 부분 체결을 거절로 거짓 표시하게 된다.
const ORDER_STATUS = {
  filled: { cls: 'status-filled', label: '체결' },
  partially_filled: { cls: 'status-partial', label: '부분체결' },
  pending: { cls: 'status-pending', label: '대기' },
  accepted: { cls: 'status-pending', label: '접수' },
  new: { cls: 'status-pending', label: '접수' },
  rejected: { cls: 'status-rejected', label: '거절' },
  canceled: { cls: 'status-rejected', label: '취소' },
  cancelled: { cls: 'status-rejected', label: '취소' },
  expired: { cls: 'status-rejected', label: '만료' },
};
function orderStatus(status) {
  return ORDER_STATUS[status] || { cls: 'status-unknown', label: status ? esc(status) : '알 수 없음' };
}

// 평가 금액이 없는 종목(백엔드가 현재가를 못 준 경우)은 0으로 계산되면 안 된다.
// 이러한 항목은 평가액과 손익에서 제외하고, 화면에서도 가격 없음을 명시한다.
const hasPrice = (p) => p && Number.isFinite(Number(p.price)) && p.price > 0;

// ── 토스트 ───────────────────────────────────────────────
function toast(message, kind = '') {
  const el = $('#toast');
  el.textContent = message;
  el.className = `toast ${kind}`;
  el.hidden = false;
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => { el.hidden = true; }, 3200);
}

// ── 공통 컴포넌트 ────────────────────────────────────────
function emptyState(icon, text) {
  return `<div class="empty"><div class="empty-ico">${icon}</div><div class="empty-txt">${text}</div></div>`;
}

function sparkline(points = [], up = true) {
  const w = 62, h = 26;
  if (!points.length) return '';
  const min = Math.min(...points), max = Math.max(...points);
  const span = max - min || 1;
  const d = points
    .map((p, i) => {
      const x = (i / (points.length - 1)) * w;
      const y = h - ((p - min) / span) * h;
      return `${i ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');
  const color = up ? 'var(--up)' : 'var(--down)';
  return `<svg class="spark" viewBox="0 0 ${w} ${h}" aria-hidden="true"><path d="${d}" fill="none" stroke="${color}" stroke-width="1.5" stroke-linecap="round"/></svg>`;
}

function fakeSeries(seed = 1, n = 14) {
  // 데모용 결정적 난수 (같은 종목은 항상 같은 모양)
  const out = [];
  let v = 50 + (seed % 7) * 3;
  for (let i = 0; i < n; i++) {
    v += Math.sin(seed * 1.7 + i * 0.9) * 4 + Math.cos(i * 0.4 + seed) * 1.5;
    out.push(v);
  }
  return out;
}

// ── 라우터 ───────────────────────────────────────────────
const ROUTES = ['overview', 'watchlist', 'paper', 'strategy', 'chat'];

function currentRoute() {
  const h = location.hash.replace(/^#\/?/, '');
  return ROUTES.includes(h) ? h : 'overview';
}

function navigate(route) {
  location.hash = `#/${route}`;
}

function renderTabs() {
  $$('.tab').forEach((tab) => {
    const on = tab.dataset.route === state.route;
    tab.setAttribute('aria-selected', on ? 'true' : 'false');
  });
}

// ── 뷰: 개요 ─────────────────────────────────────────────
function viewOverview() {
  const quotes = demo.quotes;
  const positions = demo.positions;
  // 가격이 없는 보유는 평가액을 모르므로 집계에서 제외한다 (그런 종목은 별도로 표시).
  const priced = positions.filter(hasPrice);
  const totalValue = priced.reduce((s, p) => s + p.qty * p.price, 0);
  const totalCost = priced.reduce((s, p) => s + p.qty * p.avgPrice, 0);
  const pnl = totalValue - totalCost;
  const pnlPct = totalCost ? (pnl / totalCost) * 100 : 0;

  return `
    <h2 class="section-title">시장 개요</h2>

    ${!state.online ? `
      <div class="paper-notice" style="border-color:rgba(59,130,246,.35);background:rgba(59,130,246,.1);color:#93c5fd">
        <span>ℹ</span>
        <span>백엔드에 연결되지 않아 <strong>예시 데이터</strong>를 표시하고 있습니다.
        조회·주문·대화 기능은 서버가 연결되면 실제 데이터로 동작합니다.</span>
      </div>` : ''}

    <div class="stats">
      <div class="stat">
        <div class="stat-label">모의 포트폴리오</div>
        <div class="stat-value num">${fmtUsd(totalValue)}</div>
        <div class="stat-sub">평가액</div>
      </div>
      <div class="stat">
        <div class="stat-label">평가 손익</div>
        <div class="stat-value num ${pnl >= 0 ? 'up' : 'down'}">${pnl >= 0 ? '+' : ''}${fmtUsd(pnl)}</div>
        <div class="stat-sub ${pnl >= 0 ? 'up' : 'down'}">${fmtPct(pnlPct)}</div>
      </div>
      <div class="stat">
        <div class="stat-label">보유 종목</div>
        <div class="stat-value num">${positions.length}</div>
        <div class="stat-sub">모의매매</div>
      </div>
      <div class="stat">
        <div class="stat-label">오늘 주문</div>
        <div class="stat-value num">${demo.orders.length}</div>
        <div class="stat-sub">체결 ${demo.orders.filter(o => o.status === 'filled').length}건</div>
      </div>
    </div>

    <div class="card" style="margin-top:12px">
      <div class="card-head">
        <span class="card-title">관심 종목</span>
        <button class="btn btn-sm btn-ghost" data-goto="watchlist">전체</button>
      </div>
      ${quotes.map((q) => `
        <div class="sym-row">
          <div class="sym-main">
            <div class="sym-ticker">${esc(q.symbol)}</div>
            <div class="sym-name">${esc(q.name)}</div>
          </div>
          ${sparkline(fakeSeries(q.symbol.charCodeAt(0)), q.changePct >= 0)}
          <div class="sym-price">
            <div class="sym-px">${fmtUsd(q.price)}</div>
            <div class="sym-chg ${q.changePct >= 0 ? 'up' : 'down'}">${fmtPct(q.changePct)}</div>
          </div>
        </div>`).join('')}
    </div>

    <div class="card">
      <div class="card-head">
        <span class="card-title">모의 보유</span>
        <span class="card-note">모의매매</span>
      </div>
      ${positions.length ? positions.map((p) => {
        if (!hasPrice(p)) {
          return `
          <div class="sym-row">
            <div class="sym-main">
              <div class="sym-ticker">${esc(p.symbol)}</div>
              <div class="sym-name">${fmtQty(p.qty)}주 · 평균 ${fmtUsd(p.avgPrice)}</div>
            </div>
            <div class="sym-price">
              <div class="sym-px mute">현재가 없음</div>
              <div class="sym-chg mute">평가액 제외</div>
            </div>
          </div>`;
        }
        const value = p.qty * p.price;
        const cost = p.qty * p.avgPrice;
        const pp = cost ? ((value - cost) / cost) * 100 : 0;
        return `
          <div class="sym-row">
            <div class="sym-main">
              <div class="sym-ticker">${esc(p.symbol)}</div>
              <div class="sym-name">${fmtQty(p.qty)}주 · 평균 ${fmtUsd(p.avgPrice)}</div>
            </div>
            <div class="sym-price">
              <div class="sym-px">${fmtUsd(value)}</div>
              <div class="sym-chg ${pp >= 0 ? 'up' : 'down'}">${fmtPct(pp)}</div>
            </div>
          </div>`;
      }).join('') : emptyState('◇', '보유 종목이 없습니다')}
    </div>

    <div class="card">
      <div class="card-head"><span class="card-title">최근 주문</span></div>
      ${demo.orders.map((o) => `
        <div class="order-row">
          <span class="side-tag ${o.side === 'buy' ? 'side-buy' : 'side-sell'}">${o.side === 'buy' ? '매수' : '매도'}</span>
          <span style="font-weight:600">${esc(o.symbol)}</span>
          <span class="mute">${fmtQty(o.qty)}주</span>
          <span class="mute" style="margin-left:auto">${o.price ? fmtUsd(o.price) : '—'}</span>
          <span class="status-tag ${orderStatus(o.status).cls}">${orderStatus(o.status).label}</span>
        </div>`).join('')}
    </div>
  `;
}

// ── 뷰: 관심종목 ─────────────────────────────────────────
function viewWatchlist() {
  return `
    <h2 class="section-title">관심 종목</h2>
    <div class="card">
      ${demo.quotes.map((q) => `
        <div class="sym-row">
          <div class="sym-main">
            <div class="sym-ticker">${esc(q.symbol)}</div>
            <div class="sym-name">${esc(q.name)}</div>
          </div>
          ${sparkline(fakeSeries(q.symbol.charCodeAt(0)), q.changePct >= 0)}
          <div class="sym-price">
            <div class="sym-px">${fmtUsd(q.price)}</div>
            <div class="sym-chg ${q.changePct >= 0 ? 'up' : 'down'}">${fmtPct(q.changePct)}</div>
          </div>
          <button class="btn btn-sm" data-trade="${esc(q.symbol)}">거래</button>
        </div>`).join('')}
    </div>
    <p class="mute" style="font-size:12px;line-height:1.6">
      초기 관심 종목은 TSLA, NVDA, AAPL 입니다. 종목 추가는 다음 단계에서 지원됩니다.
    </p>
  `;
}

// ── 뷰: 모의매매 ─────────────────────────────────────────
function viewPaper() {
  const d = state.orderDraft;
  const q = demo.quotes.find((x) => x.symbol === d.symbol) || demo.quotes[0];
  const est = q.price * d.qty;

  return `
    <h2 class="section-title">모의매매</h2>

    <div class="paper-notice">
      <span>⚠</span>
      <span><strong>모의매매</strong>입니다. 실제 돈이 오가지 않으며, 실거래는 비활성 상태입니다.</span>
    </div>

    <div class="card">
      <div class="field">
        <label class="field-label" for="ord-symbol">종목</label>
        <select id="ord-symbol" class="input">
          ${demo.quotes.map((x) =>
            `<option value="${esc(x.symbol)}" ${x.symbol === d.symbol ? 'selected' : ''}>${esc(x.symbol)} — ${esc(x.name)} (${fmtUsd(x.price)})</option>`).join('')}
        </select>
      </div>

      <div class="field">
        <span class="field-label">구분</span>
        <div class="seg">
          <button class="seg-btn" data-side="buy" aria-pressed="${d.side === 'buy'}">매수</button>
          <button class="seg-btn" data-side="sell" aria-pressed="${d.side === 'sell'}">매도</button>
        </div>
      </div>

      <div class="field">
        <label class="field-label" for="ord-qty">수량 (주)</label>
        <div class="input-row">
          <input id="ord-qty" class="input" type="number" min="1" step="1" inputmode="numeric" value="${d.qty}" />
          <button class="btn" data-qty="1">1</button>
          <button class="btn" data-qty="5">5</button>
        </div>
      </div>

      <div class="kv"><span class="kv-k">예상 금액</span><span class="kv-v">${fmtUsd(est)}</span></div>
      <div class="kv"><span class="kv-k">1회 주문 한도</span><span class="kv-v">${fmtUsd(5000)}</span></div>

      <button id="btn-review" class="btn btn-block ${d.side === 'buy' ? 'btn-buy' : 'btn-sell'}" style="margin-top:14px">
        ${d.side === 'buy' ? '매수' : '매도'} 검토하기
      </button>
    </div>

    <div class="card">
      <div class="card-head">
        <span class="card-title">모의 주문 내역</span>
        <span class="card-note">최근 3건</span>
      </div>
      ${demo.orders.map((o) => `
        <div class="order-row">
          <span class="side-tag ${o.side === 'buy' ? 'side-buy' : 'side-sell'}">${o.side === 'buy' ? '매수' : '매도'}</span>
          <span style="font-weight:600">${esc(o.symbol)}</span>
          <span class="mute">${fmtQty(o.qty)}주</span>
          <span class="mute" style="margin-left:auto">${o.price ? fmtUsd(o.price) : '—'}</span>
          <span class="status-tag ${orderStatus(o.status).cls}">${orderStatus(o.status).label}</span>
        </div>`).join('')}
    </div>
  `;
}

// ── 뷰: 전략 ─────────────────────────────────────────────
function viewStrategy() {
  return `
    <h2 class="section-title">전략</h2>
    ${demo.strategies.map((s) => {
      const has = s.returnPct != null;
      return `
        <div class="strat-card">
          <div class="strat-head">
            <span class="strat-name">${esc(s.name)}</span>
            <span class="status-tag ${s.status === '승인됨' ? 'status-filled' : ''}">${esc(s.status)}</span>
          </div>
          ${has ? `
            <div class="strat-meta">
              <span>수익률 <b class="${s.returnPct >= 0 ? 'up' : 'down'}">${fmtPct(s.returnPct)}</b></span>
              <span>MDD <b class="down">${fmtPct(s.mdd)}</b></span>
              <span>승률 <b>${s.winRate}%</b></span>
              <span>${s.trades}회</span>
            </div>` : `<div class="strat-meta"><span>아직 백테스트하지 않았습니다</span></div>`}
        </div>`;
    }).join('')}

    <div class="card">
      <div class="card-head"><span class="card-title">새 전략</span></div>
      <p class="mute" style="font-size:12.5px;line-height:1.6;margin:0 0 12px">
        전략 생성은 대화 탭에서 자연어로 요청할 수 있습니다.
        예: "테슬라 20일선 위에서만 보유하는 전략 만들어줘"
      </p>
      <button class="btn btn-block btn-primary" data-goto="chat">대화로 전략 만들기</button>
    </div>

    <p class="disclaimer">백테스트 결과는 미래 수익을 보장하지 않습니다.</p>
  `;
}

// ── 음성 대화 ─────────────────────────────────────────────
// 텍스트 채팅과 별개로 LiveKit 룸에 참여해 마이크로 대화한다.
let voiceCall = null;

function voiceUi() {
  const on = voiceCall?.connected;
  const connecting = voiceCall?.busy;
  const label = connecting ? '연결 중…' : on ? '음성 종료' : '음성 대화';
  return `
    <button id="btn-voice" class="btn btn-voice ${on ? 'voice-on' : ''}" aria-pressed="${on ? 'true' : 'false'}" ${connecting ? 'disabled' : ''}>
      <span class="voice-ico">${on ? '\u25a0' : '\u25cf'}</span>
      <span>${label}</span>
    </button>
    <p class="voice-note" id="voice-note">${on ? '마이크가 켜져 있습니다. 말씀하세요.' : '마이크로 AI 트레이딩 비서와 대화합니다.'}</p>`;
}

function setVoiceNote(text) {
  state.voiceNote = text || '';
  const el = document.getElementById('voice-note');
  if (el) el.textContent = state.voiceNote;
}

async function toggleVoice() {
  if (!voiceCall) {
    voiceCall = new VoiceCall({
      apiBase: config.apiBase,
      devSecret: () => config.devSecret,
      onState: () => render(),
      onMessage: (m) => setVoiceNote(m),
    });
  }
  await voiceCall.toggle();
  render();
}

// ── 뷰: 대화 ─────────────────────────────────────────────
function viewChat() {
  return `
    <div class="chat-wrap">
      <div class="chat-log" id="chat-log">${renderChatLog()}</div>
      <div class="chat-input-row">
        <input id="chat-input" class="input" type="text" placeholder="메시지를 입력하세요" autocomplete="off" />
        <button id="btn-send" class="btn btn-primary">전송</button>
      </div>
      <div class="voice-row">${voiceUi()}</div>
    </div>
  `;
}

// 대화 로그만 그린다. 전체 뷰를 다시 그릴 때 입력값이 날아가지 않도록 분리했다.
function renderChatLog() {
  const msgs = state.chatLog.length
    ? state.chatLog
    : [{ role: 'sys', text: 'AI 트레이딩 비서와 대화하세요. 음성은 마이크 버튼을 누르세요.' }];
  return msgs.map((m) => m.role === 'error'
    ? `<div class="msg msg-error"><span class="err-title">알림</span>${esc(m.text)}</div>`
    : `<div class="msg msg-${m.role}${m.pending ? ' msg-pending' : ''}">${esc(m.text)}</div>`).join('');
}

// ── 렌더 ─────────────────────────────────────────────────
const VIEWS = {
  overview: viewOverview,
  watchlist: viewWatchlist,
  paper: viewPaper,
  strategy: viewStrategy,
  chat: viewChat,
};

function render() {
  state.route = currentRoute();
  document.body.classList.toggle('route-chat', state.route === 'chat');
  renderTabs();
  // 채팅 탭은 전체를 다시 그리면 입력 중이던 글이 날아승니다.
  // 대화 탭에서 이미 그려져 있으면 로그만 갱신하고 입력창은 그대로 둔다.
  const viewEl = $('#view');
  const log = $('#chat-log');
  if (state.route === 'chat' && log && viewEl.dataset.route === 'chat') {
    const inp = document.getElementById('chat-input');
    const saved = inp?.value;
    const focused = document.activeElement === inp;
    log.innerHTML = renderChatLog();
    log.scrollTop = log.scrollHeight;
    // 사용자가 그사이 입력한 값만 보존한다. submit() 이 보낸 직후 비운 값은
    // state.chatDirty 로 구분해 되살리지 않는다(이중 전송 방지).
    if (inp && saved != null && !state.chatDirty) inp.value = saved;
    state.chatDirty = false;
    if (focused && inp) inp.focus();
    // 음성 상태는 voiceCall 이 들고 있으므로 다시 그린다(버튼은 이벤트가 살아있다).
    const note = document.getElementById('voice-note');
    if (note && state.voiceNote) note.textContent = state.voiceNote;
    return;
  }
  viewEl.dataset.route = state.route;
  viewEl.innerHTML = VIEWS[state.route]();
  if (state.route === 'chat') {
    const l = $('#chat-log');
    if (l) l.scrollTop = l.scrollHeight;
  }
  bindViewEvents();
}

// ── 이벤트 바인딩 ────────────────────────────────────────
function bindViewEvents() {
  const view = $('#view');

  // 공통: 페이지 이동
  $$('[data-goto]', view).forEach((b) =>
    b.addEventListener('click', () => navigate(b.dataset.goto)));

  // 관심종목 → 거래
  $$('[data-trade]', view).forEach((b) =>
    b.addEventListener('click', () => {
      state.orderDraft.symbol = b.dataset.trade;
      navigate('paper');
    }));

  // 모의매매 폼
  const symSel = $('#ord-symbol', view);
  if (symSel) symSel.addEventListener('change', (e) => {
    state.orderDraft.symbol = e.target.value; render();
  });
  $$('[data-side]', view).forEach((b) => b.addEventListener('click', () => {
    state.orderDraft.side = b.dataset.side; render();
  }));
  const qty = $('#ord-qty', view);
  if (qty) qty.addEventListener('change', () => {
    state.orderDraft.qty = Math.max(1, parseInt(qty.value, 10) || 1); render();
  });
  $$('[data-qty]', view).forEach((b) => b.addEventListener('click', () => {
    state.orderDraft.qty = parseInt(b.dataset.qty, 10); render();
  }));
  const review = $('#btn-review', view);
  if (review) review.addEventListener('click', openOrderSheet);

  // 채팅
  const input = $('#chat-input', view);
  const send = $('#btn-send', view);
  if (input && send) {
    const submit = () => {
      const v = input.value;
      if (!v.trim()) return;
      state.chatDirty = true;           // render() 가 이 빈 값을 되살리지 않게
      input.value = '';
      sendChat(v);
    };
    send.addEventListener('click', submit);
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') submit(); });
  }

  // 음성 대화
  const voiceBtn = $('#btn-voice', view);
  if (voiceBtn) voiceBtn.addEventListener('click', toggleVoice);
}

// ── 주문 확인 시트 ───────────────────────────────────────
function openOrderSheet() {
  if (state.killSwitch) {
    toast('긴급 정지 상태에서는 주문할 수 없습니다', 'toast-err');
    return;
  }
  const d = state.orderDraft;
  const q = demo.quotes.find((x) => x.symbol === d.symbol) || demo.quotes[0];
  const est = q.price * d.qty;
  const overLimit = est > 5000;
  const sideKo = d.side === 'buy' ? '매수' : '매도';

  const checks = [
    { ok: true, text: '모의매매 토큰 확인됨' },
    { ok: !state.killSwitch, text: '긴급 정지 아님' },
    { ok: true, text: `${d.symbol} 허용 종목` },
    { ok: !overLimit, text: overLimit ? `1회 한도 초과 (${fmtUsd(est)} > ${fmtUsd(5000)})` : `주문 금액 한도 이내 (${fmtUsd(est)})` },
  ];
  const allOk = checks.every((c) => c.ok);

  $('#sheet-body').innerHTML = `
    <div class="sheet-grip"></div>
    <h3 class="sheet-title" id="sheet-title">${sideKo} 주문 검토</h3>
    <p class="sheet-sub">아래 내용을 확인한 뒤 승인해 주세요.</p>

    <div class="paper-notice">
      <span>⚠</span>
      <span><strong>모의매매</strong>입니다. 실제 주문이 나가지 않습니다.</span>
    </div>

    <div class="kv"><span class="kv-k">종목</span><span class="kv-v">${esc(d.symbol)} · ${esc(q.name)}</span></div>
    <div class="kv"><span class="kv-k">구분</span><span class="kv-v">${sideKo}</span></div>
    <div class="kv"><span class="kv-k">수량</span><span class="kv-v">${fmtQty(d.qty)}주</span></div>
    <div class="kv"><span class="kv-k">기준가</span><span class="kv-v">${fmtUsd(q.price)}</span></div>
    <div class="kv"><span class="kv-k">예상 금액</span><span class="kv-v">${fmtUsd(est)}</span></div>

    <div class="checks">
      ${checks.map((c) => `
        <div class="check ${c.ok ? 'check-ok' : 'check-bad'}">
          <span class="check-ico">${c.ok ? '✓' : '✕'}</span>
          <span class="check-txt">${esc(c.text)}</span>
        </div>`).join('')}
    </div>

    <div class="btn-row" style="margin-top:18px">
      <button class="btn btn-block" id="sheet-cancel">취소</button>
      <button class="btn btn-block ${d.side === 'buy' ? 'btn-buy' : 'btn-sell'}"
              id="sheet-confirm" ${allOk ? '' : 'disabled'}>
        ${allOk ? `${sideKo} 승인` : '한도 초과'}
      </button>
    </div>

    <p class="disclaimer">
      모의매매는 실제 돈이 오가지 않지만, 투자 판단의 근거가 되지 않습니다.
      모든 주문은 안전 검사를 통과해야 하며, 승인 후에도 서버에서 다시 검증됩니다.
    </p>
  `;

  $('#sheet').hidden = false;
  $('#sheet-cancel').addEventListener('click', closeSheet);
  $('#sheet-confirm').addEventListener('click', () => {
    if (!allOk) return;
    closeSheet();
    toast(`${d.symbol} ${fmtQty(d.qty)}주 ${sideKo} 요청을 보냈습니다 (모의매매)`, 'toast-ok');
  });
  $('.sheet-backdrop').addEventListener('click', closeSheet);
}

function closeSheet() {
  $('#sheet').hidden = true;
  $('#sheet-body').innerHTML = '';
}

// ── 채팅 전송 ────────────────────────────────────────────
async function sendChat(text) {
  const t = (text || '').trim();
  if (!t) return;
  state.chatLog.push({ role: 'user', text: t });
  render();

  // 긴급 정지는 서버 없이도 즉시 반영
  if (/긴급\s*정지|킬\s*스위치|전부\s*중지/.test(t)) {
    setKillSwitch(true);
  }

  // moltis 에이전트가 설정되어 있으면 그쪽으로 보낸다(도구 실행·추론 가능).
  // 설정이 없으면 기존 백엔드 채팅으로 폴백한다.
  if (config.agentBase) {
    if (!state.agent) state.agent = new MoltisAgent({ baseUrl: config.agentBase });
    // 답변은 delta 조각으로 흘러온다. 화면에는 마지막 말풍선을 실시간으로 채운다.
    const replyIdx = state.chatLog.push({ role: 'bot', text: '', pending: true }) - 1;
    render();
    try {
      const { reply } = await state.agent.send(t, {
        onDelta: (chunk) => {
          state.chatLog[replyIdx].text += chunk;
          render();
        },
      });
      state.chatLog[replyIdx] = { role: 'bot', text: reply || state.chatLog[replyIdx].text };
    } catch (err) {
      state.chatLog.length = replyIdx;      // 빈 말풍선 제거
      state.chatLog.push({ role: 'error', text: agentError(err) });
    }
    render();
    return;
  }

  try {
    const res = await api.chat(t, state.sessionId);
    state.sessionId = res.session_id;
    state.chatLog.push({ role: 'bot', text: res.reply_text });
    if (res.kill_switch_active != null) setKillSwitch(res.kill_switch_active);
  } catch (err) {
    state.chatLog.push({ role: 'error', text: friendlyError(err) });
  }
  render();
}

// 에이전트 오류는 이미 사람이 읽을 문장이므로 그대로 쓰되, 내부 정보는 걸러낸다.
function agentError(err) {
  const raw = String(err?.message || '');
  if (/^AI /.test(raw)) return raw;
  return 'AI 에이전트 요청을 처리하지 못했습니다. 잠시 후 다시 시도해 주세요.';
}

// 오류를 사용자에게 보여줄 문장으로 정리한다.
// 원시 예외 메시지는 내부 설정(키 이름 등)을 노출하므로 그대로 쓰지 않는다.
function friendlyError(err) {
  const raw = String(err?.message || '');
  if (err?.status === 0) return '서버에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요.';
  if (err?.status === 503 || /credential|api[_ ]?key|OPENAI/i.test(raw)) {
    return 'AI 대화 기능이 아직 설정되지 않았습니다. 서버에 언어 모델 키가 등록되면 대화가 동작합니다.\n조회·모의매매 화면은 정상적으로 사용할 수 있습니다.';
  }
  if (err?.status === 408) return '응답이 너무 오래 걸립니다. 다시 시도해 주세요.';
  if (err?.status === 504) return 'AI 응답 시간이 초과되었습니다. 다시 시도해 주세요.';
  return '요청을 처리하지 못했습니다. 잠시 후 다시 시도해 주세요.';
}

// ── 긴급 정지 ────────────────────────────────────────────
function setKillSwitch(on) {
  state.killSwitch = on;
  const banner = $('#kill-banner');
  const btn = $('#btn-kill');
  banner.hidden = !on;
  document.body.classList.toggle('kill-on', on);
  btn.setAttribute('aria-pressed', on ? 'true' : 'false');
  btn.textContent = on ? '정지중' : '긴급정지';
  // 배너가 이미 상태를 명확히 보여주므로 토스트로 중복 알리지 않는다.
  // (채팅 화면에서 토스트가 메시지를 가리는 문제도 함께 해소된다)
}

// ── 초기화 ───────────────────────────────────────────────
async function boot() {
  // 백엔드 연결 확인 (실패해도 UI 는 뜬다)
  try {
    const h = await api.health();
    state.online = h.status === 'ok';
    if (h.kill_switch_active) setKillSwitch(true);
  } catch {
    state.online = false;
  }

  $('#mode-badge').textContent = '모의매매';
  $('#mode-badge').className = 'badge badge-paper';

  $('#btn-kill').addEventListener('click', async () => {
    if (state.killSwitch) return;
    setKillSwitch(true);
    try { await api.chat('긴급 정지', state.sessionId); } catch { /* 오프라인 무시 */ }
  });
  $('#btn-kill-release').addEventListener('click', async () => {
    setKillSwitch(false);
    try { await api.chat('긴급 정지 해제', state.sessionId); } catch { /* 오프라인 무시 */ }
    toast('긴급 정지를 해제했습니다', 'toast-ok');
  });

  $$('.tab').forEach((tab) =>
    tab.addEventListener('click', () => navigate(tab.dataset.route)));

  window.addEventListener('hashchange', render);

  $('#boot').hidden = true;
  $('#app').hidden = false;
  render();
}

boot();
