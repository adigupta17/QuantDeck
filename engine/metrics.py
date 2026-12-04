import numpy as np
import pandas as pd

TRADING_DAYS = 252
def compute_metrics(equity: pd.Series, trades: pd.DataFrame | None = None) -> dict:
    """Compute portfolio performance, risk, and trade statistics from an equity curve."""
    if equity is None or len(equity) == 0:
        return {
            "Total Return": np.nan,
            "Annualized Return (CAGR)": np.nan,
            "Sharpe Ratio": np.nan,
            "Max Drawdown": np.nan,
            "Win Rate": np.nan,
            "Completed Trades": 0,
            "Final Value": np.nan,
        }

    eq = equity.astype(float).dropna()
    if len(eq) == 0:
        return {
            "Total Return": np.nan,
            "Annualized Return (CAGR)": np.nan,
            "Sharpe Ratio": np.nan,
            "Max Drawdown": np.nan,
            "Win Rate": np.nan,
            "Completed Trades": 0,
            "Final Value": np.nan,
        }

    start_val = eq.iloc[0]
    end_val = eq.iloc[-1]

    #total return
    total_return = (end_val / start_val) - 1.0 if start_val > 0 else np.nan

    #compound annual growth rate 
    n_periods = len(eq) - 1
    years = n_periods / TRADING_DAYS
    if years > 0 and start_val > 0 and end_val > 0:
        cagr = (end_val / start_val) ** (1.0 / years) - 1.0
    else:
        cagr = np.nan

    #daily returns, annualized Sharpe ratio
    daily_returns = eq.pct_change().dropna()
    if len(daily_returns) > 1 and daily_returns.std(ddof=1) > 0:
        sharpe = (daily_returns.mean() / daily_returns.std(ddof=1)) * np.sqrt(TRADING_DAYS)
    else:
        sharpe = np.nan

    #maximum drawdown 
    running_max = eq.cummax()
    drawdown = (eq / running_max) - 1.0
    max_drawdown = drawdown.min() if len(drawdown) > 0 else np.nan

    #trade metrics 
    completed_trades = 0
    win_rate = np.nan

    if trades is not None and not trades.empty:
        pnl_col = next((col for col in ("PnL", "pnl", "Profit") if col in trades.columns), None)
        if pnl_col is not None:
            pnls = pd.to_numeric(trades[pnl_col], errors="coerce").dropna()
            if "Action" in trades.columns:
                sell_mask = trades["Action"].astype(str).str.upper() == "SELL"
                if sell_mask.any():
                    pnls = pd.to_numeric(trades.loc[sell_mask, pnl_col], errors="coerce").dropna()
            completed_trades = int(len(pnls))
            if completed_trades > 0:
                win_rate = float((pnls > 0).mean())

    return {
        "Total Return": float(total_return) if pd.notna(total_return) else np.nan,
        "Annualized Return (CAGR)": float(cagr) if pd.notna(cagr) else np.nan,
        "Sharpe Ratio": float(sharpe) if pd.notna(sharpe) else np.nan,
        "Max Drawdown": float(max_drawdown) if pd.notna(max_drawdown) else np.nan,
        "Win Rate": win_rate,
        "Completed Trades": completed_trades,
        "Final Value": float(end_val),
    }