#!/usr/bin/env python3
"""
Phase 9.5: CLI Entrypoint for Controlled Forward Market Data Collection.
Executes supervised, bounded collection sessions with append-only storage,
session manifests, and data quality analysis reports.
"""

import argparse
import asyncio
import logging
import os
import signal
import sys
from typing import Optional

# Ensure project root is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from backend.app.market_data.forward.collector import (
    ConcurrentCollectionError,
    DEFAULT_MAX_QUOTE_SILENCE_SECONDS,
    ForwardDataCollector,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("forward_collector")


def parse_args():
    parser = argparse.ArgumentParser(
        description="Controlled Forward Market Data Collector for XAU/USD (Phase 9.5)",
    )
    parser.add_argument(
        "--symbol",
        type=str,
        default="XAUUSD",
        help="Instrument symbol to collect (default: XAUUSD)",
    )
    parser.add_argument(
        "--duration",
        "--duration-seconds",
        dest="duration",
        type=float,
        default=None,
        help="Bounded duration in seconds to collect (default: unbounded until manual stop)",
    )
    parser.add_argument(
        "--max-ticks",
        type=int,
        default=None,
        help="Bounded maximum number of ticks to collect (default: unbounded)",
    )
    parser.add_argument(
        "--session-id",
        type=str,
        default=None,
        help="Custom session identifier (default: auto-generated timestamped ID)",
    )
    parser.add_argument(
        "--storage-dir",
        type=str,
        default="data/forward_market/exness/XAUUSD",
        help="Storage root directory for session data (default: data/forward_market/exness/XAUUSD)",
    )
    parser.add_argument(
        "--provider",
        type=str,
        default="exness",
        help="Market data provider name (default: exness)",
    )
    parser.add_argument(
        "--account-env",
        type=str,
        default="demo",
        help="Account environment (default: demo)",
    )
    parser.add_argument(
        "--max-silence-seconds",
        type=float,
        default=DEFAULT_MAX_QUOTE_SILENCE_SECONDS,
        help=f"Max continuous open-socket quote silence seconds before clean abort (<=0 disables; default: {DEFAULT_MAX_QUOTE_SILENCE_SECONDS})",
    )
    return parser.parse_args()


async def main():
    args = parse_args()

    collector = ForwardDataCollector(
        symbol=args.symbol,
        storage_root=args.storage_dir,
        session_id=args.session_id,
        duration_seconds=args.duration,
        max_ticks=args.max_ticks,
        provider=args.provider,
        account_environment=args.account_env,
        max_quote_silence_seconds=args.max_silence_seconds,
    )

    loop = asyncio.get_running_loop()

    # Register OS signal handlers for graceful shutdown
    def handle_sig(sig):
        logger.info(f"Received signal {sig.name}; initiating graceful collector shutdown...")
        collector.stop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, lambda s=sig: handle_sig(s))
        except NotImplementedError:
            # Signal handlers not implemented on some non-Unix platforms
            pass

    logger.info("======================================================================")
    logger.info("PHASE 9.5: SUPERVISED FORWARD MARKET DATA COLLECTOR")
    logger.info("======================================================================")
    logger.info(f"Instrument:        {collector.symbol}")
    logger.info(f"Session ID:        {collector.session_id}")
    logger.info(f"Storage Directory: {collector.session_dir}")
    logger.info(f"Bounded Duration:  {collector.duration_seconds}s" if collector.duration_seconds else "Bounded Duration:  None (unbounded)")
    logger.info(f"Max Ticks:         {collector.max_ticks}" if collector.max_ticks else "Max Ticks:         None (unbounded)")
    logger.info("Press Ctrl+C at any time to gracefully terminate collection.")
    logger.info("======================================================================")

    try:
        report = await collector.run_async()
        logger.info("\n" + report.to_markdown())
        print(f"\nSession artifacts saved in: {collector.session_dir}")
        print(f"Manifest:       {collector.session_dir / 'manifest.json'}")
        print(f"Quality Report: {collector.session_dir / 'quality_report.md'}")
        print(f"Raw Quotes:     {collector.session_dir / 'quotes.jsonl'}")
    except ConcurrentCollectionError as e:
        logger.error(f"Concurrent collection blocked: {e}")
        sys.exit(2)
    except FileExistsError as e:
        logger.error(f"Session collision blocked: {e}")
        sys.exit(3)
    except Exception as e:
        logger.error(f"Collection failed: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
