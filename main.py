"""Pump.fun paper sprint: momentum churn bot.

Buys fresh coins that already show real trading (so the size cap allows a
meaningful stake), 0.05 SOL each, at most 5 open. Sells the whole position
on +30% (curve price vs entry price), -20%, or after ~600 slots, whichever
comes first. Churning through many coins is deliberate: the guardrail needs
round trips of >=0.01 SOL on >=20 coins, and small stakes cap drawdown.
Deterministic: decisions depend only on batch data, iteration is sorted.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot  # noqa: E402

STAKE = 50_000_000          # 0.05 SOL, above the 0.01 round-trip floor
MIN_CAP = 20_000_000        # only enter when cap allows >=0.02 SOL
MIN_TRADES = 3              # some real activity first
MAX_HOLD_SLOTS = 600
TAKE_PROFIT = 1.30
STOP_LOSS = 0.80
SLIPPAGE = 10_000

entry_price = {}   # mint -> virtual quote/token at buy decision
entry_slot = {}
bought = set()
sold = set()
first_price = {}


def price(curve):
    if curve.virtual_token_reserves <= 0:
        return None
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def on_batch(state, batch):
    caps = state.hello["caps"]
    orders = []
    # exits first, sorted for determinism
    for mint in sorted(state.positions):
        curve = state.curves.get(mint)
        if curve is None or curve.complete or mint in sold:
            continue
        p = price(curve)
        ep = entry_price.get(mint)
        aged = state.slot - entry_slot.get(mint, state.slot) >= MAX_HOLD_SLOTS
        hit = p is not None and ep and (p >= ep * TAKE_PROFIT or p <= ep * STOP_LOSS)
        if hit or aged:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": state.positions[mint].token_amount,
                           "max_slippage_bps": SLIPPAGE})
            sold.add(mint)
    # entries
    slots = caps["max_open_positions"] - state.committed_position_count()
    free = state.free_cash_lamports()
    tx = state.tx_fee_lamports()
    for e in batch["events"]:
        if len(orders) >= caps["max_orders_per_batch"] or slots <= 0:
            break
        mint = e["mint"]
        if mint in bought or mint in state.positions:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        p = price(curve)
        if mint not in first_price and p:
            first_price[mint] = p
        if curve.trades < MIN_TRADES:
            continue
        if p and first_price.get(mint) and p < first_price[mint] * 1.05:
            continue  # wait for upward momentum, skip flat/dead coins
        cap = state.max_buy_lamports(mint)
        if cap < MIN_CAP:
            continue
        amount = min(cap, STAKE)
        if amount < 10_000_000 or free < amount + tx:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": SLIPPAGE})
        bought.add(mint)
        entry_price[mint] = price(curve)
        entry_slot[mint] = state.slot
        free -= amount + tx
        slots -= 1
    return orders[: caps["max_orders_per_batch"]]


if __name__ == "__main__":
    makefun_bot.run(on_batch)
