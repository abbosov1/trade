"""
Standalone Windows MetaTrader 5 Bridge Service.
Run this script on a Windows machine with MetaTrader 5 installed.
It exposes authenticated, strictly read-only market data endpoints for the Linux quantitative platform.
"""

import os
from datetime import datetime, timezone
from typing import List, Optional
from fastapi import Depends, FastAPI, HTTPException, Header, Query, status
from pydantic import BaseModel

# Try importing Windows-native MetaTrader 5 package
try:
    import MetaTrader5 as mt5
    MT5_AVAILABLE = True
except ImportError:
    MT5_AVAILABLE = False

BRIDGE_API_KEY = os.getenv("MT5_BRIDGE_API_KEY", "local_secure_bridge_token_987654321")

app = FastAPI(
    title="Windows MetaTrader 5 Read-Only Market Data Bridge",
    version="1.0.0",
    description="Exposes read-only market data and instrument specifications from native MT5."
)


def verify_token(authorization: Optional[str] = Header(None)):
    if not authorization or authorization.replace("Bearer ", "") != BRIDGE_API_KEY:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing bridge API token"
        )


@app.on_event("startup")
def startup():
    if MT5_AVAILABLE:
        if not mt5.initialize():
            print("WARNING: mt5.initialize() failed! Error code:", mt5.last_error())
        else:
            print("MetaTrader 5 initialized successfully.")
    else:
        print("MetaTrader5 python module not installed (requires Windows).")


@app.on_event("shutdown")
def shutdown():
    if MT5_AVAILABLE:
        mt5.shutdown()


@app.get("/health")
def health():
    connected = False
    if MT5_AVAILABLE:
        info = mt5.terminal_info()
        connected = info is not None and info.connected
    return {
        "status": "healthy" if connected or not MT5_AVAILABLE else "degraded",
        "mt5_installed": MT5_AVAILABLE,
        "mt5_connected": connected
    }


@app.get("/terminal-info", dependencies=[Depends(verify_token)])
def terminal_info():
    if not MT5_AVAILABLE:
        raise HTTPException(status_code=503, detail="MT5 module unavailable on this system")
    info = mt5.terminal_info()
    if not info:
        raise HTTPException(status_code=503, detail="Could not retrieve terminal info")
    return info._asdict()


@app.get("/symbols/gold", dependencies=[Depends(verify_token)])
def discover_gold_symbols():
    if not MT5_AVAILABLE:
        return {"symbols": ["XAUUSD", "GOLD"]}
    symbols = mt5.symbols_get()
    gold_variants = [
        s.name for s in symbols
        if "XAU" in s.name.upper() or "GOLD" in s.name.upper()
    ]
    return {"symbols": gold_variants}


@app.get("/symbols/{symbol}/spec", dependencies=[Depends(verify_token)])
def get_symbol_spec(symbol: str):
    if not MT5_AVAILABLE:
        raise HTTPException(status_code=503, detail="MT5 module unavailable")
    s_info = mt5.symbol_info(symbol.upper())
    if not s_info:
        raise HTTPException(status_code=404, detail=f"Symbol {symbol} not found on broker")

    # Map MT5 symbol_info to canonical BrokerInstrumentSpecification dict
    return {
        "symbol": s_info.name,
        "broker_name": "MetaTrader5_Broker",
        "server": "MT5_Server",
        "retrieval_timestamp": datetime.now(timezone.utc).isoformat(),
        "digits": s_info.digits,
        "point": s_info.point,
        "tick_size": s_info.trade_tick_size or s_info.point,
        "tick_value": s_info.trade_tick_value or 1.0,
        "contract_size": s_info.trade_contract_size or 100.0,
        "volume_min": s_info.volume_min,
        "volume_max": s_info.volume_max,
        "volume_step": s_info.volume_step,
        "stops_level": s_info.trade_stops_level,
        "margin_initial": s_info.margin_initial or 0.05,
        "margin_maintenance": s_info.margin_maintenance or 0.05,
        "margin_currency": s_info.currency_margin,
        "profit_currency": s_info.currency_profit,
        "swap_long": s_info.swap_long,
        "swap_short": s_info.swap_short,
        "swap_mode": s_info.swap_mode,
        "swap_rollover3days": s_info.swap_rollover3days,
        "trade_mode": s_info.trade_mode,
        "is_trading_allowed": True
    }


@app.get("/quote/{symbol}", dependencies=[Depends(verify_token)])
def get_quote(symbol: str):
    if not MT5_AVAILABLE:
        raise HTTPException(status_code=503, detail="MT5 module unavailable")
    tick = mt5.symbol_info_tick(symbol.upper())
    if not tick:
        raise HTTPException(status_code=404, detail=f"No tick quote for {symbol}")
    return {
        "symbol": symbol.upper(),
        "timestamp": datetime.fromtimestamp(tick.time, tz=timezone.utc).isoformat(),
        "bid": tick.bid,
        "ask": tick.ask,
        "spread": round(tick.ask - tick.bid, 2),
        "last": tick.last or tick.bid,
        "volume": tick.volume
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8001)
