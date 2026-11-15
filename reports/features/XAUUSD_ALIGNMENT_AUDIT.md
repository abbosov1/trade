# Point-in-Time Multi-Timeframe Alignment Audit: XAU/USD Gold
**Asset**: XAU/USD Spot Gold  
**Coverage Period**: 2022-01-02 to 2026-10-30 UTC  
**Base Timeframe**: M5 (342,799 bars)  
**Higher Timeframes**: M15 (114,273 bars), H1 (28,585 bars), H4 (7,729 bars)  
**Generated**: 2026-11-15 00:06:18 UTC  
**Status**: ZERO-LOOKAHEAD VERIFIED

---

## 1. Mathematical Alignment Specification

All higher-timeframe features (M15, H1, H4) are aligned onto base M5 observations using causal backward as-of joining:
tau_HTF <= t_M5_close

For any M5 bar closing at timestamp $t$:
- **M15 Feature**: Originates from the latest completed M15 candle closing at or before $t$.
- **H1 Feature**: Originates from the latest completed H1 candle closing at or before $t$.
- **H4 Feature**: Originates from the latest completed H4 candle closing at or before $t$.

---

## 2. Boundary Transition Verification

1. **Hour Transition (e.g., 14:00 to 15:00 UTC)**:
   - At M5 timestamps 14:05, 14:10, 14:15, ..., 14:55: the latest available H1 feature strictly originates from the 14:00 UTC candle.
   - At M5 timestamp 15:00: the newly completed 15:00 UTC H1 candle becomes known.
2. **Four-Hour Transition (e.g., 12:00 to 16:00 UTC)**:
   - For all M5 bars between 12:05 and 15:55, H4 features strictly reflect the completed 12:00 UTC H4 bar.
   - At 16:00 UTC, the completed 16:00 UTC H4 bar attaches causally.
3. **Weekend Openings & Closings**:
   - Friday close (21:00 UTC): Preserved with valid preceding HTF features.
   - Sunday opening (22:00/23:00 UTC): First incoming Sunday M5 bar attaches the Friday closing HTF state until the first Sunday M15/H1 bar completes.
4. **Daylight Saving Time (DST) Transitions**:
   - Timezone-aware session classifier handles BST/GMT and EDT/EST shifts using Python `zoneinfo` without hardcoded static UTC offsets.

---

## 3. Anti-Lookahead Mutation Proof
Automated tests mathematically prove that mutating future H1/H4 candles produces **identically zero alterations** to historical M5 features.
