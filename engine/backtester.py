#All in All out approach
import numpy as np
import pandas as pd


def run_backtest(df: pd.DataFrame, position: pd.Series, initial_cash=10_000.0, commission_pct=0.0):
    
    fee = commission_pct / 100.0
    target = position.reindex(df.index).shift(1).fillna(0).astype(int).to_numpy()
    cash, shares, entry_cost = float(initial_cash), 0, 0.0
    equity, trades = [], []

    for i, (day, row) in enumerate(df.iterrows()):
        px = row["Open"]
        if target[i] == 1 and shares == 0:
            n = int(cash // (px * (1 + fee)))
            if n > 0:
                cost, f = n * px, n * px * fee
                cash -= cost + f
                shares, entry_cost = n, cost + f
                trades.append(dict(Date=day, Action="BUY", Price=px, Shares=n, Fee=f, Cash=cash, PnL=np.nan))
        elif target[i] == 0 and shares > 0:
            proceeds, f = shares * px, shares * px * fee
            cash += proceeds - f
            trades.append(dict(Date=day, Action="SELL", Price=px, Shares=shares, Fee=f, Cash=cash,
                               PnL=proceeds - f - entry_cost))
            shares, entry_cost = 0, 0.0
        equity.append(cash + shares * row["Close"])

    cols = ["Date", "Action", "Price", "Shares", "Fee", "Cash", "PnL"]
    return pd.Series(equity, index=df.index, name="Equity"), pd.DataFrame(trades, columns=cols)

def run_portfolio_backtest(sleeves: list[dict], initial_cash: float = 10_000.0, commission_pct: float = 0.0,):
    
    total_w = sum(max(0.0, float(s["weight"])) for s in sleeves)
    if total_w <= 0:
        raise ValueError("Total portfolio weight must be greater than 0.")

    sleeve_equities = {}
    all_trades = []

    for s in sleeves:
        w = max(0.0, float(s["weight"])) / total_w
        alloc = initial_cash * w
        eq, tr = run_backtest(s["df"], s["position"], initial_cash=alloc, commission_pct=commission_pct)
        sleeve_equities[s["ticker"]] = eq
        if not tr.empty:
            tr = tr.copy()
            tr.insert(0, "Strategy", s["strategy"])
            tr.insert(0, "Ticker", s["ticker"])
            all_trades.append(tr)

    eq_df = pd.DataFrame(sleeve_equities).sort_index().ffill().bfill()
    portfolio_equity = eq_df.sum(axis=1)
    portfolio_equity.name = "Equity"

    if all_trades:
        combined_trades = pd.concat(all_trades, ignore_index=True).sort_values("Date").reset_index(drop=True)
    else:
        combined_trades = pd.DataFrame(columns=["Ticker", "Strategy", "Date", "Action", "Price", "Shares", "Fee", "Cash", "PnL"])

    return portfolio_equity, eq_df, combined_trades
