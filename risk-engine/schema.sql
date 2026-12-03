-- PHASE 5 — Risk Engine 감사 로그 및 일일 집계
-- V1.2 §5: "모든 검사 기록 보존"

CREATE TABLE IF NOT EXISTS risk_decisions (
    audit_id        TEXT PRIMARY KEY,
    request_id      TEXT NOT NULL,
    decided_at      REAL NOT NULL,
    channel         TEXT NOT NULL,          -- voice-paper | voice-live
    user_id         TEXT,
    market          TEXT NOT NULL,
    symbol          TEXT NOT NULL,
    side            TEXT NOT NULL,
    qty             REAL NOT NULL,
    order_type      TEXT NOT NULL DEFAULT 'market',
    approved        INTEGER NOT NULL,       -- 0/1
    reasons         TEXT,                   -- JSON array
    checks          TEXT,                   -- JSON object
    estimated_price REAL,
    estimated_notional REAL,
    kill_switch     INTEGER NOT NULL DEFAULT 0,
    token_scopes    TEXT,
    duration_ms     REAL
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_risk_request
    ON risk_decisions (request_id);
CREATE INDEX IF NOT EXISTS ix_risk_time ON risk_decisions (decided_at);
CREATE INDEX IF NOT EXISTS ix_risk_symbol ON risk_decisions (symbol, decided_at);

-- 일일 누적 금액 (승인된 주문 기준)
CREATE TABLE IF NOT EXISTS daily_totals (
    day      TEXT NOT NULL,       -- YYYY-MM-DD
    channel  TEXT NOT NULL,
    user_id  TEXT NOT NULL DEFAULT '',
    notional REAL NOT NULL DEFAULT 0,
    count    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, channel, user_id)
);

-- Kill Switch 상태 (프로세스 재시작에도 유지)
CREATE TABLE IF NOT EXISTS kill_switch (
    scope      TEXT PRIMARY KEY,   -- 'global' | 'user:<id>'
    active     INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    reason     TEXT
);

-- 허용 종목
CREATE TABLE IF NOT EXISTS symbol_allowlist (
    symbol   TEXT PRIMARY KEY,
    enabled  INTEGER NOT NULL DEFAULT 1,
    added_at REAL NOT NULL
);

INSERT OR IGNORE INTO symbol_allowlist (symbol, enabled, added_at)
VALUES ('TSLA', 1, 0), ('NVDA', 1, 0), ('AAPL', 1, 0);

-- 운영 한도 (단일 행 설정)
CREATE TABLE IF NOT EXISTS risk_limits (
    id                     INTEGER PRIMARY KEY CHECK (id = 1),
    max_order_notional     REAL NOT NULL,
    max_daily_notional     REAL NOT NULL,
    max_position_qty       REAL NOT NULL,
    max_price_age_ms       INTEGER NOT NULL,
    max_leverage           REAL NOT NULL,
    max_daily_loss         REAL NOT NULL
);

INSERT OR IGNORE INTO risk_limits
    (id, max_order_notional, max_daily_notional, max_position_qty,
     max_price_age_ms, max_leverage, max_daily_loss)
VALUES (1, 5000, 20000, 100, 60000, 1.0, 500);
