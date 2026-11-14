# Windows MetaTrader 5 Bridge Service (Read-Only)

This standalone service runs on a Windows machine that has the official MetaTrader 5 desktop terminal installed. It connects to the local MT5 terminal and provides an authenticated, strictly read-only HTTP interface for the Linux-hosted AI Quantitative Trading Platform.

---

## 🔒 Security & Read-Only Guarantees
- Strictly read-only: No trading functions (`order_send()`, `order_modify()`, `order_close()`) are implemented or called.
- Authenticated via `MT5_BRIDGE_API_KEY` Bearer token.
- Listens by default only on `127.0.0.1:8001` (localhost).

---

## 🚀 How to Run on Windows

1. Install requirements:
   ```cmd
   pip install MetaTrader5 fastapi uvicorn httpx
   ```

2. Launch MetaTrader 5 desktop terminal and log in to your demo account.

3. Start the bridge service:
   ```cmd
   set MT5_BRIDGE_API_KEY=local_secure_bridge_token_987654321
   python main.py
   ```

4. The bridge is now available at `http://localhost:8001/health`.
