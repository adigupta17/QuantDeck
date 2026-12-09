from datetime import date, timedelta

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from engine import theme as T
from engine.backtester import run_backtest
from engine.data import fetch_prices
from engine.metrics import TRADING_DAYS, compute_metrics
from engine.strategies import STRATEGIES

PERIODS = {"1Y": 365, "3Y": 3 * 365, "5Y": 5 * 365}
WARMUP_DAYS = 450  # extra history so indicators are ready on the first day shown
H = 300
H_MAX = 500

st.set_page_config(page_title="QuantDeck", page_icon="📈", layout="wide")
st.markdown(T.CSS, unsafe_allow_html=True)

if "holdings" not in st.session_state:
    st.session_state.holdings = [
        {"ticker": "AAPL", "weight": 60.0, "strategy": "Moving Average Crossover"},
        {"ticker": "NVDA", "weight": 40.0, "strategy": "RSI"},
    ]

if "maximized_chart" not in st.session_state:
    st.session_state.maximized_chart = None

if "price_slide_idx" not in st.session_state:
    st.session_state.price_slide_idx = 0
    

@st.cache_data(show_spinner="Fetching data…")
def load(ticker, start, end):
    return fetch_prices(ticker, start, end)

def render_param_controls(container, strat_name: str, key_prefix: str) -> dict:
    if strat_name == "Moving Average Crossover":
        fast = container.slider("Fast SMA (days)", 5, 49, 20, key=f"{key_prefix}_fast")
        slow = container.slider("Slow SMA (days)", 50, 250, 50, key=f"{key_prefix}_slow")
        container.caption("Fast range (5–49) stays below slow range (50–250).")
        return dict(fast=fast, slow=slow)
    if strat_name == "RSI":
        period = container.slider("RSI period (days)", 5, 30, 14, key=f"{key_prefix}_rsi_p")
        oversold = container.slider("Oversold – buy below", 10, 45, 30, key=f"{key_prefix}_os")
        overbought = container.slider("Overbought – sell above", 55, 90, 70, key=f"{key_prefix}_ob")
        container.caption("Oversold (10–45) always stays below overbought (55–90).")
        return dict(period=period, oversold=oversold, overbought=overbought)
    if strat_name == "Bollinger Bands":
        window = container.slider("Window (days)", 10, 60, 20, key=f"{key_prefix}_bb_w")
        num_std = container.slider("Std deviations", 1.0, 3.5, 2.0, 0.1, key=f"{key_prefix}_bb_sd")
        exit_at = container.radio("Sell when price crosses", ["Middle band", "Upper band"], key=f"{key_prefix}_bb_ex")
        return dict(window=window, num_std=num_std, exit_at=exit_at)
    if strat_name == "Volume Breakout":
        vol_win = container.slider("Volume SMA window (days)", 5, 60, 20, key=f"{key_prefix}_vb_w")
        vol_mult = container.slider("Volume spike multiplier", 1.2, 5.0, 1.5, 0.1, key=f"{key_prefix}_vb_mult")
        return dict(window=vol_win, volume_mult=vol_mult)
    vol_win = container.slider("Volume window (days)", 5, 60, 20, key=f"{key_prefix}_rv_w")
    rvol_th = container.slider("RVOL breakout threshold", 1.2, 5.0, 2.0, 0.1, key=f"{key_prefix}_rv_th")
    return dict(volume_window=vol_win, rvol_threshold=rvol_th)

def build_single_price_fig(ticker_sym: str, price_df: pd.DataFrame, strat_res, trade_df: pd.DataFrame):
    rows = 2 if strat_res.panel else 1
    fig = make_subplots(
        rows=rows, cols=1, shared_xaxes=True, vertical_spacing=0.03,
        row_heights=[0.68, 0.32] if strat_res.panel else [1.0],)
    fig.add_trace(
        go.Scatter(x=price_df.index, y=price_df["Close"], name=ticker_sym, line=dict(color=T.CYAN, width=1.6)),
        row=1, col=1,)
    palette = [T.ORANGE, T.GREEN, T.PURPLE]
    for i, (lbl, s) in enumerate(strat_res.overlays.items()):
        band = "band" in lbl.lower()
        fig.add_trace(
            go.Scatter(
                x=price_df.index, y=s.loc[price_df.index], name=lbl,
                line=dict(color=T.PURPLE if band else palette[i % 3], width=1, dash="dot" if band else "solid"),),
            row=1, col=1,)
    for act, sym, colr in [("BUY", "triangle-up", T.GREEN), ("SELL", "triangle-down", T.RED)]:
        t = trade_df[trade_df["Action"] == act]
        fig.add_trace(
            go.Scatter(
                x=t["Date"], y=t["Price"], mode="markers", name=act,
                marker=dict(symbol=sym, size=11, color=colr, line=dict(width=1, color="#0a0c0f")), ),
            row=1, col=1, )
    if strat_res.panel:
        p = strat_res.panel
        fig.add_trace(
            go.Scatter(x=price_df.index, y=p["series"].loc[price_df.index], name=p["name"], line=dict(color=T.ORANGE, width=1.2)),
            row=2, col=1, )
        for lv in p["levels"]:
            fig.add_hline(y=lv, line_dash="dash", line_color="#2a3040", row=2, col=1)
    return fig

#sidebar
sb = st.sidebar


def label(text):
    sb.markdown(f'<div class="sec">{text}</div>', unsafe_allow_html=True)


label("Mode")
mode = sb.radio("Mode", ["Single Asset", "Multi-Stock Portfolio"], horizontal=True, label_visibility="collapsed")

label("Market")
bench_t = sb.text_input("Benchmark", "SPY", max_chars=10, key="bench_ticker").upper().strip()

strat_names = list(STRATEGIES)
holding_configs = []

if mode == "Single Asset":
    ticker = sb.text_input("Ticker symbol", "AAPL", max_chars=10, key="single_ticker").upper().strip()
    label("Strategy")
    name = sb.selectbox("Strategy", strat_names, label_visibility="collapsed", key="single_strat")
    label("Parameters")
    params = render_param_controls(sb, name, "single")
else:
    label("Portfolio Holdings")
    add_t_col, add_btn_col = sb.columns([4, 1], vertical_alignment="bottom")
    new_ticker = add_t_col.text_input("Add ticker", "", placeholder="MSFT", max_chars=10, key="new_holding_ticker").upper().strip()
    if add_btn_col.button("+", key="add_holding_btn", width="stretch", help="Add ticker to portfolio"):
        candidate = new_ticker or "MSFT"
        existing = {h["ticker"] for h in st.session_state.holdings}
        if candidate not in existing:
            st.session_state.holdings.append({
                "ticker": candidate,
                "weight": 20.0,
                "strategy": strat_names[0],})
            st.rerun()
    remove_idx = None
    for idx, h in enumerate(st.session_state.holdings):
        with sb.container(border=True):
            r_top_1, r_top_2, r_del = st.columns([2.2, 1.8, 0.8], vertical_alignment="bottom")
            h_ticker = r_top_1.text_input("Ticker", h["ticker"], max_chars=10, key=f"h_t_{idx}").upper().strip()
            h_weight = r_top_2.number_input("Weight %", min_value=0.0, max_value=100.0, value=float(h["weight"]), step=5.0, key=f"h_w_{idx}")
            if len(st.session_state.holdings) > 1 and r_del.button("✕", key=f"h_del_{idx}", help="Remove holding"):
                remove_idx = idx
            h_strat = st.selectbox("Strategy", strat_names, index=strat_names.index(h["strategy"]) if h["strategy"] in strat_names else 0, key=f"h_s_{idx}")
            st.session_state.holdings[idx] = {"ticker": h_ticker, "weight": h_weight, "strategy": h_strat}
            holding_configs.append({"ticker": h_ticker, "weight": h_weight, "strategy": h_strat})

    if remove_idx is not None:
        st.session_state.holdings.pop(remove_idx)
        st.rerun()

    w_sum = sum(x["weight"] for x in holding_configs)
    sb.caption(f"Weights auto-normalize to 100% (current sum: {w_sum:.1f}%).")

    label("Strategy Parameters")
    active_cfg_idx = sb.selectbox(
        "Configure parameters for",
        range(len(holding_configs)),
        format_func=lambda i: f"{holding_configs[i]['ticker'] or '—'} ({holding_configs[i]['strategy']})",
        key="param_target_idx",
    )
    per_holding_params = {}
    for i, cfg in enumerate(holding_configs):
        if i == active_cfg_idx:
            per_holding_params[i] = render_param_controls(sb, cfg["strategy"], f"p_{i}")
        else:
            per_holding_params[i] = {}



label("Time period")
if hasattr(st, "segmented_control"):
    period = sb.segmented_control("Period", list(PERIODS), default="3Y", label_visibility="collapsed") or "3Y"
else:
    period = sb.radio("Period", list(PERIODS), index=1, horizontal=True, label_visibility="collapsed")

label("Initial investment")
cash0 = sb.number_input("Amount ($)", min_value=100, max_value=10_000_000, value=10_000, step=1_000)
fee = sb.number_input("Commission per trade (%)", 0.0, 5.0, 0.0, step=0.05)

if mode == "Single Asset":
    hdr_badges = f'<span class="badge">{ticker or "—"}</span><span class="badge">{name}</span>'
else:
    alloc_str = ", ".join(f"{c['ticker'] or '—'} {c['weight']:.0f}%" for c in holding_configs)
    hdr_badges = f'<span class="badge">Portfolio ({len(holding_configs)})</span><span class="badge">{alloc_str}</span>'

st.markdown(
    f'<div class="topbar"><span class="brand">QUANTDECK · STRATEGY BACKTESTER</span>'
    f'{hdr_badges}<span class="badge">vs {bench_t or "—"}</span><span class="badge">{period}</span>'
    f'<span class="badge">All-In / All-Out</span></div>',
    unsafe_allow_html=True,)

#New Compute for individual NAV graph
sleeves = []
try:
    end = date.today()
    start = end - timedelta(days=PERIODS[period])
    fetch_start = start - timedelta(days=WARMUP_DAYS)
    cut_ts = pd.Timestamp(start)

    bench_raw = load(bench_t, fetch_start, end)
    bench = bench_raw.loc[cut_ts:]
    if len(bench) < 30:
        raise ValueError("Not enough benchmark data in this period (need at least 30 trading days).")
    bench_eq, _ = run_backtest(bench, pd.Series(1, index=bench.index), cash0, fee)

    if mode == "Single Asset":
        raw = load(ticker, fetch_start, end)
        res = STRATEGIES[name](raw, **params)
        df = raw.loc[cut_ts:]
        if len(df) < 30:
            raise ValueError("Not enough data in this period (need at least 30 trading days).")
        equity, trades = run_backtest(df, res.position, cash0, fee)
        bench_eq = bench_eq.reindex(equity.index).ffill().bfill()
        series_label = name
        sleeve_eq_df = None
    else:
        for i, cfg in enumerate(holding_configs):
            if not cfg["ticker"]:
                raise ValueError(f"Holding #{i + 1} is missing a ticker symbol.")
            raw_i = load(cfg["ticker"], fetch_start, end)
            res_i = STRATEGIES[cfg["strategy"]](raw_i, **per_holding_params[i])
            df_i = raw_i.loc[cut_ts:]
            if len(df_i) < 30:
                raise ValueError(f"Not enough data for {cfg['ticker']} in this period.")
            sleeves.append({
                "ticker": cfg["ticker"],
                "strategy": cfg["strategy"],
                "weight": cfg["weight"],
                "df": df_i,
                "res": res_i,
                "position": res_i.position,})
        equity, sleeve_eq_df, trades = run_portfolio_backtest(sleeves, initial_cash=cash0, commission_pct=fee)
        bench_eq = bench_eq.reindex(equity.index).ffill().bfill()
        series_label = "Portfolio"
except Exception as e:
    st.error(f"⚠️ {e}")
    st.stop()

sm, bm = compute_metrics(equity, trades), compute_metrics(bench_eq)


label("Strategy")
name = sb.selectbox("Strategy", list(STRATEGIES), label_visibility="collapsed")

label("Parameters")
# Ranges for paired parameters never overlap, so they can never be equal.
if name == "Moving Average Crossover":
    params = dict(fast=sb.slider("Fast SMA (days)", 5, 49, 20),
                  slow=sb.slider("Slow SMA (days)", 50, 250, 50))
    sb.caption("Fast range (5–49) stays below slow range (50–250).")
elif name == "RSI":
    params = dict(period=sb.slider("RSI period (days)", 5, 30, 14),
                  oversold=sb.slider("Oversold – buy below", 10, 45, 30),
                  overbought=sb.slider("Overbought – sell above", 55, 90, 70))
    sb.caption("Oversold (10–45) always stays below overbought (55–90).")
else:
    params = dict(window=sb.slider("Window (days)", 10, 60, 20),
                  num_std=sb.slider("Std deviations", 1.0, 3.5, 2.0, 0.1),
                  exit_at=sb.radio("Sell when price crosses", ["Middle band", "Upper band"]))


#compute 
try:
    end = date.today()
    start = end - timedelta(days=PERIODS[period])
    raw = load(ticker, start - timedelta(days=WARMUP_DAYS), end)
    bench_raw = load(bench_t, start - timedelta(days=WARMUP_DAYS), end)

    res = STRATEGIES[name](raw, **params)
    df, bench = raw.loc[pd.Timestamp(start):], bench_raw.loc[pd.Timestamp(start):]
    if len(df) < 30:
        raise ValueError("Not enough data in this period (need at least 30 trading days).")

    equity, trades = run_backtest(df, res.position, cash0, fee)
    bench_eq, _ = run_backtest(bench, pd.Series(1, index=bench.index), cash0, fee)
    bench_eq = bench_eq.reindex(equity.index).ffill().bfill()
except Exception as e:
    st.error(f"error {e}")
    st.stop()

sm, bm = compute_metrics(equity, trades), compute_metrics(bench_eq)

#kpi strip
pct = lambda v: "—" if pd.isna(v) else f"{v:+.1%}" if abs(v) < 10 else f"{v:+.0%}"
tone = lambda v: "pos" if v > 0 else "neg" if v < 0 else ""
kpis = [
    ("Total return", pct(sm["Total Return"]), "big", f"{bench_t}: {pct(bm['Total Return'])}"),
    ("Sharpe ratio", f"{sm['Sharpe Ratio']:.2f}", "", f"{bench_t}: {bm['Sharpe Ratio']:.2f}"),
    ("Max drawdown", f"{sm['Max Drawdown']:.1%}", "neg", f"{bench_t}: {bm['Max Drawdown']:.1%}"),
    ("CAGR", pct(sm["Annualized Return (CAGR)"]), tone(sm["Annualized Return (CAGR)"]),
     f"{bench_t}: {pct(bm['Annualized Return (CAGR)'])}"),
    ("Win rate", "—" if pd.isna(sm["Win Rate"]) else f"{sm['Win Rate']:.0%}", "", "closed trades"),
    ("Trades", f"{sm['Completed Trades']}", "", "round trips"),
    ("Final value", f"${sm['Final Value']:,.0f}", "", f"{bench_t}: ${bm['Final Value']:,.0f}"),
]

st.markdown('<div class="kpis">' + "".join(
    f'<div class="kpi"><span class="kpi-l">{l}</span><span class="kpi-v {c}">{v}</span><span class="kpi-s">{s}</span></div>'
    for l, v, c, s in kpis) + "</div>", unsafe_allow_html=True)


# ======================= CHARTS =======================
def rolling_sortino(s: pd.Series, window: int = 63) -> pd.Series:
    r = s.pct_change()
    downside = r.clip(upper=0.0)
    down_dev = np.sqrt((downside ** 2).rolling(window).mean())
    ann_ret = r.rolling(window).mean() * TRADING_DAYS
    return ann_ret / down_dev.replace(0, np.nan) / np.sqrt(TRADING_DAYS)


def render_chart_card(
    container,
    chart_key: str,
    title: str,
    sub: str,
    fig: go.Figure,
    default_h: int = H,
    is_price_carousel: bool = False,
    slide_label: str = "",
):
    is_max = st.session_state.maximized_chart == chart_key
    chart_h = H_MAX if is_max else default_h

    with container.container(border=True):
        if is_price_carousel:
            h_title, h_sub, h_prev, h_cnt, h_next, h_zoom = st.columns(
                    [2.6, 3.2, 0.85, 0.75, 0.85, 0.85], vertical_alignment="center")
        else:
            h_title, h_sub, h_zoom = st.columns([4.5, 4.9, 1.0], vertical_alignment="center")

        h_title.markdown(f'<div class="ph"><span>{title}</span></div>', unsafe_allow_html=True)
        h_sub.markdown(f'<div class="ph"><span class="ph-sub">{sub}</span></div>', unsafe_allow_html=True)

        if is_price_carousel:
            n_slides = len(sleeves)
            cur = st.session_state.price_slide_idx % n_slides
            if h_prev.button("←", key="price_prev_btn", help="Previous stock"):
                st.session_state.price_slide_idx = (cur - 1) % n_slides
                st.rerun()

            h_cnt.markdown(f'<div class="ph-cnt">{slide_label}</div>', unsafe_allow_html=True)

            if h_next.button("→", key="price_next_btn", help="Next stock"):
                st.session_state.price_slide_idx = (cur + 1) % n_slides
                st.rerun()

        btn_icon = "↙" if is_max else "⤢"
        btn_help = "Minimize graph" if is_max else "Maximize graph"
        if h_zoom.button(btn_icon, key=f"zoom{chart_key}", help=btn_help):
            st.session_state.maximized_chart = None if is_max else chart_key
            st.rerun()

        st.plotly_chart(T.style(fig, chart_h), config={"displayModeBar": False}, width="stretch")


if mode == "Single Asset":
    price_fig = build_single_price_fig(ticker, df, res, trades)
    price_sub = f"{ticker} · {name}"
    price_carousel = False
    price_slide_label = ""
else:
    n_sleeves = len(sleeves)
    slide_idx = st.session_state.price_slide_idx % n_sleeves
    active_sleeve = sleeves[slide_idx]
    t_sub = trades[trades["Ticker"] == active_sleeve["ticker"]] if not trades.empty else trades
    price_fig = build_single_price_fig(active_sleeve["ticker"], active_sleeve["df"], active_sleeve["res"], t_sub)
    price_sub = f"{active_sleeve['ticker']} · {active_sleeve['strategy']}"
    price_carousel = True
    price_slide_label = f"{slide_idx + 1}/{n_sleeves}"

eq = go.Figure()
eq.add_trace(go.Scatter(x=equity.index, y=equity, name=series_label, line=dict(color=T.CYAN, width=2)))
eq.add_trace(go.Scatter(x=bench_eq.index, y=bench_eq, name=f"Buy & hold {bench_t}", line=dict(color=T.ORANGE, width=1.5, dash="dash")))
eq.add_hline(y=cash0, line_dash="dot", line_color="#2a3040")

sleeves_fig = go.Figure()


if mode == "Multi-Stock Portfolio" and sleeve_eq_df is not None:
    s_palette = [T.CYAN, T.ORANGE, T.GREEN, T.PURPLE, T.RED]
    for idx, col_name in enumerate(sleeve_eq_df.columns):
        sleeves_fig.add_trace(go.Scatter(
            x=sleeve_eq_df.index, y=sleeve_eq_df[col_name], name=col_name,
            line=dict(color=s_palette[idx % len(s_palette)], width=1.6),
        ))
else:
    sleeves_fig.add_annotation(
        text="Switch to Multi-Stock Portfolio mode to view individual asset sleeves",
        showarrow=False, font=dict(color=T.GREY),
    )

sortino_fig = go.Figure()
sortino_fig.add_trace(go.Scatter(x=equity.index, y=rolling_sortino(equity), name=series_label, line=dict(color=T.CYAN, width=1.5)))
sortino_fig.add_trace(go.Scatter(x=bench_eq.index, y=rolling_sortino(bench_eq), name=bench_t, line=dict(color=T.GREY, width=1, dash="dash")))
sortino_fig.add_hline(y=0, line_color="#2a3040")

dd = go.Figure()
dd.add_trace(go.Scatter(x=equity.index, y=equity / equity.cummax() - 1, name=series_label, fill="tozeroy",
                        line=dict(color=T.RED, width=1.3), fillcolor="rgba(255,107,107,0.15)"))
dd.add_trace(go.Scatter(x=bench_eq.index, y=bench_eq / bench_eq.cummax() - 1, name=bench_t, line=dict(color=T.GREY, width=1, dash="dash")))
dd.update_yaxes(tickformat=".0%")

roll = lambda s: (lambda r: r.rolling(63).mean() / r.rolling(63).std() * np.sqrt(TRADING_DAYS))(s.pct_change())
rs = go.Figure()
rs.add_trace(go.Scatter(x=equity.index, y=roll(equity), name=series_label, line=dict(color=T.GREEN, width=1.5)))
rs.add_trace(go.Scatter(x=bench_eq.index, y=roll(bench_eq), name=bench_t, line=dict(color=T.GREY, width=1, dash="dash")))
rs.add_hline(y=0, line_color="#2a3040")

sells = trades[trades["Action"] == "SELL"]
pl = go.Figure(go.Bar(x=sells["Date"], y=sells["PnL"], name="P&L",
                      marker_color=[T.GREEN if v > 0 else T.RED for v in sells["PnL"]]))
if sells.empty:
    pl.add_annotation(text="No completed trades in this period", showarrow=False, font=dict(color=T.GREY))
pl.update_yaxes(tickprefix="$")

sr = equity.pct_change().dropna()
hist = go.Figure()
hist.add_trace(go.Histogram(x=sr[sr != 0] * 100, name=series_label, nbinsx=40, marker_color=T.CYAN, opacity=0.65))
hist.add_trace(go.Histogram(x=bench_eq.pct_change().dropna() * 100, name=bench_t, nbinsx=40, marker_color=T.ORANGE, opacity=0.45))
hist.update_layout(barmode="overlay")
hist.update_xaxes(ticksuffix="%")


chart_specs = {
    "price": ("Price & signals", price_sub, price_fig),
    "equity": ("Equity curve", "portfolio value ($)", eq),
    "sleeves": ("Asset sleeves", "allocated equity ($)", sleeves_fig),
    "sortino": ("Rolling Sortino", "63-day window", sortino_fig),
    "drawdown": ("Drawdown", "peak-to-trough", dd),
    "sharpe": ("Rolling Sharpe", "63-day window", rs),
    "pnl": ("Trade P&L", "per closed trade ($)", pl),
    "dist": ("Return distribution", "daily % · strategy: invested days", hist),
}

max_key = st.session_state.maximized_chart
if max_key in chart_specs:
    m_title, m_sub, m_fig = chart_specs[max_key]
    render_chart_card(
        st,
        max_key,
        m_title,
        m_sub,
        m_fig,
        is_price_carousel=(max_key == "price" and price_carousel),
        slide_label=price_slide_label if max_key == "price" else "",
    )
else:
    #row 1: Price & signals | Equity curve
    c1, c2 = st.columns(2)
    render_chart_card(
        c1,
        "price",
        *chart_specs["price"],
        is_price_carousel=price_carousel,
        slide_label=price_slide_label,
    )
    render_chart_card(c2, "equity", *chart_specs["equity"])

    # Row 2: Asset sleeves | Rolling Sortino
    c_s1, c_s2 = st.columns(2)
    render_chart_card(c_s1, "sleeves", *chart_specs["sleeves"])
    render_chart_card(c_s2, "sortino", *chart_specs["sortino"])

    # Row 3: Drawdown | Rolling Sharpe
    c3, c4 = st.columns(2)
    render_chart_card(c3, "drawdown", *chart_specs["drawdown"])
    render_chart_card(c4, "sharpe", *chart_specs["sharpe"])

    # Row 4: Trade P&L | Return distribution
    c5, c6 = st.columns(2)
    render_chart_card(c5, "pnl", *chart_specs["pnl"])
    render_chart_card(c6, "dist", *chart_specs["dist"])

# Row 5: Trade log
with st.container(border=True):
    st.markdown('<div class="ph"><span>Trade log</span><span class="ph-sub">every simulated order</span></div>', unsafe_allow_html=True)
    if trades.empty:
        st.info("No trades in this period. Try loosening the parameters or a longer period.")
    else:
        st.dataframe(trades.round(2), hide_index=True)
        fname = f"{ticker}_{name.replace(' ', '_')}_trades.csv" if mode == "Single Asset" else "portfolio_trades.csv"
        st.download_button("⬇ Download trade log (CSV)", trades.to_csv(index=False), fname, "text/csv")
