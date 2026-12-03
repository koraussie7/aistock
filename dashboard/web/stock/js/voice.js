// 음성 대화 — LiveKit 룸에 참여해 마이크 오디오를 에이전트로 보내고, 응답 오디오를 재생한다.
//
// 대화 탭의 텍스트 채팅과 별개로 동작한다. 서버(voice-agent/agent.py)는 LiveKit 룸에
// 에이전트로 접속해 있고, 이 모듈은 브라우저를 같은 룸에 참가시킨다.
//
// 필요한 조건:
//   - 토큰 서버(voice-agent/token_server.py)가 실행 중이고 LIVEKIT_* 가 설정되어 있을 것
//   - HTTPS(또는 localhost). 마이크는 보안 컨텍스트에서만 열린다.
//
// livekit-client 는 CDN 에서 동적으로 불러온다(빌드 단계 없는 이 앱의 구조에 맞춤).
// 불러오기에 실패하면 조용히 비활성 상태로 남고, 텍스트 채팅은 계속 동작한다.

const CDN = 'https://esm.sh/livekit-client@2';

let sdk = null;
let sdkError = null;

async function loadSdk() {
  if (sdk) return sdk;
  if (sdkError) throw sdkError;
  try {
    const mod = await import(/* @vite-ignore */ CDN);
    // Room 만 꺼내면 RoomEvent 를 잃는다. 이벤트 이름은 RoomEvent 에 있으므로
    // 모듈 전체를 보관한다 (예전에는 RoomEvent 가 undefined 라 연결이 바로 죽었다).
    if (!mod.Room || !mod.RoomEvent) throw new Error('livekit-client: unexpected module shape');
    sdk = mod;
    return sdk;
  } catch (err) {
    sdkError = err;
    throw err;
  }
}

export class VoiceCall {
  /**
   * @param {object} opts
   * @param {string} opts.apiBase   채팅 API 의 base URL (/chat, /health 와 같은 곳)
   * @param {() => string} opts.devSecret  토큰 서버용 X-Dev-Secret
   * @param {(s: string) => void} opts.onState  'idle'|'connecting'|'connected'|'error'
   * @param {(m: string) => void} [opts.onMessage] 사용자 안내 문구
   */
  constructor(opts) {
    this.opts = opts;
    this.room = null;
    this.connected = false;
    this.busy = false;
    // 우리가 붙인 <audio> 엘리먼트. 룸을 떠날 때 반드시 제거해야
    // 이전 응답 오디오가 계속 재생되지 않는다.
    this.audioEls = new Set();
    this.tracks = new Set();
  }

  attachAudio(track) {
    const el = track.attach();
    el.autoplay = true;
    el.style.display = 'none';
    document.body.appendChild(el);
    this.audioEls.add(el);
    this.tracks.add(track);
  }

  detachAudio(track) {
    if (!track) return;
    track.detach().forEach((el) => { el.remove(); this.audioEls.delete(el); });
    this.tracks.delete(track);
  }

  state(s) { this.opts.onState?.(s); }
  note(m) { this.opts.onMessage?.(m); }

  // 마이크 권한을 먼저 확인한다. 권한이 없으면 LiveKit 까지 갈 필요가 없고,
  // 사용자에게 "마이크를 허용하세요" 라는 정확한 안내를 줄 수 있다.
  async ensureMic() {
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error('이 브라우저에서는 마이크를 사용할 수 없습니다.');
    }
    if (!window.isSecureContext) {
      throw new Error('음성 대화는 HTTPS(또는 localhost)에서만 동작합니다.');
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      stream.getTracks().forEach((t) => t.stop());
    } catch (err) {
      const name = err?.name || '';
      if (name === 'NotAllowedError' || name === 'SecurityError') {
        throw new Error('마이크 권한이 거부되었습니다. 브라우저 설정에서 허용한 뒤 다시 시도해 주세요.');
      }
      if (name === 'NotFoundError') throw new Error('마이크 장치를 찾을 수 없습니다.');
      throw new Error('마이크를 시작할 수 없습니다.');
    }
  }

  async fetchToken() {
    const headers = { 'Content-Type': 'application/json' };
    const secret = this.opts.devSecret?.();
    if (secret) headers['X-Dev-Secret'] = secret;
    const res = await fetch(`${this.opts.apiBase}/token`, {
      method: 'POST',
      headers,
      body: JSON.stringify({}),
    });
    if (!res.ok) {
      let detail = '';
      try { detail = (await res.json()).detail || ''; } catch { /* 본문 없음 */ }
      if (res.status === 503) {
        throw new Error('음성 서버가 LiveKit 자격 증명 없이 실행 중입니다. (LIVEKIT_URL / API_KEY / API_SECRET)');
      }
      if (res.status === 401) {
        throw new Error('토큰 서버 인증에 실패했습니다. (DEV_TOKEN_SERVER_SECRET)');
      }
      throw new Error(detail || `음성 토큰을 받지 못했습니다 (${res.status}).`);
    }
    return res.json();
  }

  async start() {
    if (this.connected || this.busy) return;
    this.busy = true;
    this.state('connecting');
    try {
      await this.ensureMic();
      const [mod, tok] = await Promise.all([loadSdk(), this.fetchToken()]);
      const { Room, RoomEvent } = mod;

      const room = new Room({
        adaptiveStream: false,
        dynacast: false,
        audioCaptureDefaults: { echoCancellation: true, noiseSuppression: true },
      });
      this.room = room;

      // 원격(에이전트) 오디오를 실제로 소리 나게 연결한다.
      room.on(RoomEvent.TrackSubscribed, (track, pub, participant) => {
        if (track.kind === 'audio') this.attachAudio(track);
        this.note(`${participant?.identity || '에이전트'} 음성 연결됨`);
      });
      room.on(RoomEvent.TrackUnsubscribed, (track) => this.detachAudio(track));
      room.on(RoomEvent.Disconnected, () => {
        this.connected = false;
        this.cleanupAudio();
        this.state('idle');
      });

      await room.connect(tok.url, tok.token);
      await room.localParticipant.setMicrophoneEnabled(true);

      this.connected = true;
      this.state('connected');
      this.note('음성 대화에 연결되었습니다. 말씀하세요.');
    } catch (err) {
      this.state('error');
      this.note(err?.message || '음성 대화를 시작하지 못했습니다.');
      await this.stop();
    } finally {
      this.busy = false;
    }
  }

  async stop() {
    const room = this.room;
    this.room = null;
    this.connected = false;
    this.cleanupAudio();
    if (room) {
      try { await room.disconnect(); } catch { /* 이미 끊김 */ }
    }
    this.state('idle');
  }

  cleanupAudio() {
    // 룸이 남아 있으면 구독된 트랙마다 detach 하고, 그 뒤 남은 엘리먼트도 확실히 지운다.
    this.tracks.forEach((t) => {
      try { t.detach().forEach((el) => el.remove()); } catch { /* 이미 detach 됨 */ }
    });
    this.tracks.clear();
    this.audioEls.forEach((el) => {
      try { el.pause(); } catch { /* 무시 */ }
      el.remove();
    });
    this.audioEls.clear();
  }

  async toggle() {
    if (this.connected) await this.stop();
    else await this.start();
  }
}
