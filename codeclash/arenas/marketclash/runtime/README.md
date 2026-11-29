# MarketClash Workspace

Edit `trader.py`. It must define `on_step(observation)`, which returns a list of actions.

## The market

- One synthetic asset traded in a limit order book: continuous double auction, price-time priority.
- Prices and quantities are **integers**. Prices are in ticks, 1 tick = $0.01 (a price of `10050` is $100.50).
- The asset has a hidden fundamental value that moves randomly and occasionally jumps. Its starting
  level is drawn anew for every trading day, so it cannot be memorized.
- Besides the submitted bots, the market contains background traders: zero-intelligence noise traders,
  market makers, momentum traders, fundamental traders (noisy view of the value) and a few informed
  traders (exact view of the value).
- Time is discrete. At every step all participants decide from the same snapshot, then all actions are
  applied in a random order. Computing faster gives no advantage; deciding better does.
- Self-trade prevention: an order that would trade against your own resting order is cancelled.

## Bot interface

```python
def on_step(obs: dict) -> list[dict]:
    return []
```

`obs` contains:

| key | meaning |
|---|---|
| `step`, `n_steps` | current step (0-based) and steps per trading day |
| `best_bid`, `best_ask` | best prices, or `None` if that side is empty |
| `bids`, `asks` | top 5 levels as `[price, total_qty]`, best first |
| `last_price` | last trade price, or `None` |
| `trades` | public trades of the previous step: `[price, qty, aggressor_side]` |
| `position`, `cash` | your inventory (shares) and cash (ticks) |
| `open_orders` | your resting orders: `{order_id, side, price, qty}` |
| `fills` | your fills during the previous step: `{order_id, side, price, qty}` |
| `limits` | `max_position`, `max_order_qty`, `max_orders_per_step`, `max_open_orders` |

Actions (applied in the order returned):

```python
{"type": "limit", "side": "buy", "price": 10045, "qty": 2}   # rests if not immediately filled
{"type": "limit", "side": "buy", "price": 10045, "qty": 2, "ioc": True}  # immediate-or-cancel: the unfilled rest is dropped
{"type": "market", "side": "sell", "qty": 1}                 # no price limit; unfilled remainder is dropped
{"type": "cancel", "order_id": 17}
{"type": "cancel_all"}
```

Invalid actions are rejected (see `reject_samples` in the logs). Orders that could push your position
beyond `max_position` (counting your resting orders on the same side) are rejected. `max_open_orders` counts
resting orders, so immediate-or-cancel orders do not use it up.
Module-level state persists across steps within a day; every day starts a fresh process.
Each `on_step` call has a short time limit (default 0.05 s). A call that exceeds it counts as an error, and
your bot misses every step until that call finishes. Repeated errors (timeouts or exceptions) disable the bot
for the rest of the day and cancel its resting orders.

## Scoring

Each round simulates several trading days. Your score for a day is your PnL in dollars: cash plus
inventory valued at the asset's fundamental value at the close. The round score is your mean daily PnL.

## Logs

After each round, `/logs/rounds/<round>/` contains:

- `market_results.json`: per-player summary (mean/std PnL, Sharpe, drawdown, errors, rejected orders).
- `days/day_<i>.json`: per-day details: the price path (`prices`: `[best_bid, best_ask, last]` per step),
  the anonymous trade tape (`trades`: `[step, price, qty, aggressor]`), and each bot's results.

While a round is played, bots cannot read these logs or the day's seed; tournament seeds are not
predictable from earlier rounds. Each bot runs as its own unprivileged user: it cannot read the other
bots' directories or signal their processes.

## Local testing

The runner in this workspace is the same one the arena uses. It simulates the arena's market: the
engine in `market/` with the parameters in `market_params.json`, which the real game uses too.

```bash
python run_market.py --agent me=trader.py --agent rival=trader.py --sims 2 --output /tmp/mc/results.json
```

Edits to `run_market.py`, `market/` or `market_params.json` only affect your local tests, never the
real game.
