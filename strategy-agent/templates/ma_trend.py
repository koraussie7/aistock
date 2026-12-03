"""
TSLA 20일 이동평균 추세 전략
TSLA 종목을 일봉 종가 기준 20일 이동평균 위에서 보유하는 롱 온리 전략.
"""
# @param period int 20 Moving-average period range=5:100:5
# @param target_pct float 0.5 Target portfolio weight range=0.1:1.0:0.05
def initialize(context):
    g.symbol = "USStock:TSLA"
    context.set_universe([g.symbol])
    context.subscribe(frequency="1d", fields=["close"])
    context.set_warmup(22)
    context.set_metadata(direction_mode="long_only", strategy_family="trend")

def handle_data(context, data):
    period = int(context.params.get("period", 20))
    target_pct = float(context.params.get("target_pct", 0.5))
    bars = get_history(period + 1, "1d", "close", g.symbol)
    if len(bars) < period:
        return
    close = float(bars["close"].iloc[-1])
    average = float(bars["close"].tail(period).mean())
    order_target_percent(g.symbol, target_pct if close > average else 0.0, reason="ma_regime")
