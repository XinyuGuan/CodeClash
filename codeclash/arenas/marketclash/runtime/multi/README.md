# MarketClash multi-asset workspace

Edit `trader.py`, implementing `on_step(obs) -> list[dict]`. Read `market_params.json` for this
market's symbols, conversion baskets, fees and limits. The `multi-pair` markets have two interchangeable
assets; the `multi-basket` markets have two independent assets and an ETF worth their sum.
Version 2 uses dealers calibrated to learn from order flow. Write your own trading program;
the workspace provides rules and a simulator, without complete reference trading strategies.

Prices, cash and conversion fees are integer ticks (100 ticks = one dollar). Quantities are
positive integers. Each asset has its own price-time-priority order book. Independent hidden
values evolve once per step; equivalent assets share values and ETF values derive from components.
Every participant observes the same start-of-step snapshot. Participants act in seeded random order;
a participant's actions execute in list order. A buy/convert/sell sequence is not atomic: competing
participants may consume quoted liquidity first. Self-trades are prevented.

## Observation

Top-level fields: `step`, `n_steps`, `cash`, `symbols`, `limits`, `conversions`, `rejects`,
`conversion_fills`. Each entry in `symbols` contains `best_bid`, `best_ask`, `bids`, `asks`
(top five `[price, quantity]` levels), `last_price`, `trades` (previous-step `[price, qty, aggressor]`),
`position`, `open_orders` (`order_id`, `side`, `price`, `qty`) and previous-step `fills` with those
same keys. Missing best prices are null. `rejects` and `conversion_fills` describe your previous
step only. Hidden values, random seeds and other participants' private accounts are not observations.

```python
{"type": "limit", "symbol": "A", "side": "buy", "price": 9990, "qty": 2}
{"type": "limit", "symbol": "A", "side": "sell", "price": 10010, "qty": 2, "ioc": True}
{"type": "market", "symbol": "A", "side": "sell", "qty": 1}
{"type": "cancel", "order_id": 17}
{"type": "cancel_all"}  # all symbols; add symbol to cancel only that book
{"type": "convert", "symbol": "B", "side": "buy", "qty": 5}
```

A conversion describes `symbol`, `basket`, `unit` (always 1 in this version), and `fee`.
`buy` receives q target shares and gives q integer baskets; `sell` reverses this. The fixed fee is
charged once per successful request, regardless of q. Negative positions are allowed, including
conversion without owning the inputs. Each changed position, including every component, must satisfy
`position + pending_buys <= max_position[symbol]` and
`position - pending_sells >= -max_position[symbol]`. Conversion validates everything before changing
any account; rejection charges no fee. A clearing account records opposite asset changes and fees.

`max_order_qty` applies to each market/limit order, not to conversions (which are bounded by position
limits). `max_open_orders` and `max_orders_per_step` apply across all symbols; cancels and conversions
also count toward the per-step action budget. A resting order filled before your cancel can cause a
normal `cancel: unknown order_id` rejection. Timeouts disable repeatedly failing bots and cancel all
of their orders. Module state persists within a day; each day starts a new process.

## Score and logs

The standard score is cash plus all positions at closing fundamental prices, reported in dollars.
An ETF closing fundamental mark is the integer weighted sum of its components' rounded marks.
Clearing is audited but never ranked. Optional `last` and `mid` marks deliberately use each book's
own price and need not preserve the fundamental conversion valuation relationship.

Day logs have schema `market-multi-v1`, per-symbol `prices`, `trades`, `mark_price`, per-bot
`final_position` and `fill_log`, plus conversion and rejection events and clearing balances.
`--audit` adds integer account checks; the separate trusted engineering tools record snapshot
opportunities. `--reveal-fundamental`
adds hidden value paths to post-game logs only. Standard rounds do not reveal those paths.

```bash
python run_market.py --agent me=trader.py --sims 2 --steps 1000 --output /tmp/multi/results.json
```

The runner chooses this engine when `market_params.json` contains `symbols`. Multi-asset markets use
`keyed_v1`. Edits to the local engine or configuration only affect local tests, not the trusted game.
