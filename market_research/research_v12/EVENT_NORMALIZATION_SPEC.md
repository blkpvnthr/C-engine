# Event Normalization Spec (V12 L1-M2)

## Event schema (UTC nanoseconds)
- Quote: `(ts:i8, bid_px:f8, ask_px:f8, bid_sz:f8, ask_sz:f8)` — top of book (NBBO).
- Trade: `(ts:i8, price:f8, size:f8)`.
Quote-size units normalized to **shares** (verify provider convention over the observation window;
SIP quote-size conventions have changed historically — record the convention per ingestion chunk).

## Deterministic processing
1. Sort by `ts`; stable order; dedup identical events.
2. Validity: two-sided, positive prices/sizes, finite, `ask ≥ bid`. **Crossed** (`ask<bid`) excluded;
   **locked** (`ask==bid`) allowed-but-flagged; **stale** (gap since last valid > 5s) flagged.
3. As-of alignment: for any decision/trade timestamp, use the most recent event with `event_ts ≤ ts`
   (strict for window right edge). Never associate with a future event.
4. Equal-timestamp ambiguity resolved conservatively (treat as not-yet-available for the decision).
5. Exchange event timestamp vs receipt timestamp distinguished where the feed provides both.
6. Missing periods → explicit validity masks; no interpolation of future-derived values.

## Provenance (per ingestion chunk)
symbol, feed (`sip`), start/end, row count, sha256, quote-size convention, corporate-action adjustment,
retrieval timestamp. Credentials never logged or persisted.
