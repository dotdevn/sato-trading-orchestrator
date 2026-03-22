"""Deterministic risk gate — evaluate and size MarketSignals."""

from __future__ import annotations

from sato.config import RiskConfig
from sato.models.account import PortfolioSnapshot
from sato.models.risk import RiskDecision, RiskReasonCode
from sato.models.signals import MarketSignal, SignalSide
from sato.risk import circuit_breakers, limits, sizing


def evaluate_signal(
    signal: MarketSignal,
    portfolio: PortfolioSnapshot,
    config: RiskConfig,
    *,
    circuit_open: bool = False,
    min_confidence: float = 0.0,
) -> RiskDecision:
    """Evaluate a single signal. Pure function — no I/O, no LLM."""
    side = signal.side.value

    if signal.side.value not in config.allowed_sides:
        return RiskDecision(
            signal_id=signal.signal_id,
            symbol=signal.symbol,
            side=side,
            approved=False,
            reason_codes=[RiskReasonCode.INVALID_SIDE],
        )

    if not signal.tradable:
        return RiskDecision(
            signal_id=signal.signal_id,
            symbol=signal.symbol,
            side=side,
            approved=False,
            reason_codes=[RiskReasonCode.NON_TRADABLE],
        )

    if signal.confidence < min_confidence:
        return RiskDecision(
            signal_id=signal.signal_id,
            symbol=signal.symbol,
            side=side,
            approved=False,
            reason_codes=[RiskReasonCode.BELOW_MIN_CONFIDENCE],
        )

    breaker = circuit_breakers.check_circuit_breaker(
        portfolio, config, circuit_open=circuit_open
    )
    if breaker:
        return RiskDecision(
            signal_id=signal.signal_id,
            symbol=signal.symbol,
            side=side,
            approved=False,
            reason_codes=[breaker],
            notes="Circuit breaker open",
        )

    price = signal.price_hint
    if price is None or price <= 0:
        return RiskDecision(
            signal_id=signal.signal_id,
            symbol=signal.symbol,
            side=side,
            approved=False,
            reason_codes=[RiskReasonCode.UNKNOWN_PRICE],
        )

    reasons: list[RiskReasonCode] = []

    open_pos = limits.check_max_open_positions(portfolio, signal, config)
    if open_pos:
        return RiskDecision(
            signal_id=signal.signal_id,
            symbol=signal.symbol,
            side=side,
            approved=False,
            reason_codes=[open_pos],
        )

    if signal.side == SignalSide.BUY:
        qty, notional, size_notes = sizing.size_shares(
            equity=portfolio.equity, price=price, config=config
        )
        if qty <= 0:
            return RiskDecision(
                signal_id=signal.signal_id,
                symbol=signal.symbol,
                side=side,
                approved=False,
                reason_codes=[RiskReasonCode.ZERO_QTY],
                notes=",".join(size_notes),
            )

        exposure = limits.check_gross_exposure(portfolio, notional, config)
        if exposure:
            return RiskDecision(
                signal_id=signal.signal_id,
                symbol=signal.symbol,
                side=side,
                approved=False,
                reason_codes=[exposure],
                sized_qty=qty,
                max_notional=notional,
            )

        bp = limits.check_buying_power(portfolio, notional, signal.side)
        if bp:
            return RiskDecision(
                signal_id=signal.signal_id,
                symbol=signal.symbol,
                side=side,
                approved=False,
                reason_codes=[bp],
                sized_qty=qty,
                max_notional=notional,
            )

        if "notional_cap" in size_notes:
            reasons.append(RiskReasonCode.NOTIONAL_CAP)
        if "position_pct_cap" in size_notes:
            reasons.append(RiskReasonCode.POSITION_PCT_CAP)
        reasons.append(RiskReasonCode.APPROVED)

        return RiskDecision(
            signal_id=signal.signal_id,
            symbol=signal.symbol,
            side=side,
            approved=True,
            reason_codes=reasons,
            sized_qty=qty,
            max_notional=notional,
            limit_price=price,
            notes=",".join(size_notes),
        )

    # SELL path — size to sellable shares, capped by notional
    pos = portfolio.position_for(signal.symbol)
    if pos is None or pos.sellable_qty <= 0:
        return RiskDecision(
            signal_id=signal.signal_id,
            symbol=signal.symbol,
            side=side,
            approved=False,
            reason_codes=[RiskReasonCode.INSUFFICIENT_SHARES],
        )

    max_qty_by_notional = config.max_notional_per_trade_usd / price
    qty = min(pos.sellable_qty, max_qty_by_notional)
    qty = float(int(qty * 10_000) / 10_000)
    if qty <= 0:
        return RiskDecision(
            signal_id=signal.signal_id,
            symbol=signal.symbol,
            side=side,
            approved=False,
            reason_codes=[RiskReasonCode.ZERO_QTY],
        )

    sell_check = limits.check_sellable(portfolio, signal, qty)
    if sell_check:
        return RiskDecision(
            signal_id=signal.signal_id,
            symbol=signal.symbol,
            side=side,
            approved=False,
            reason_codes=[sell_check],
        )

    would_day_trade = True  # conservative: treat same-day sells as potential DT
    dt = circuit_breakers.check_day_trade_limit(
        portfolio, config, would_be_day_trade=would_day_trade
    )
    if dt:
        return RiskDecision(
            signal_id=signal.signal_id,
            symbol=signal.symbol,
            side=side,
            approved=False,
            reason_codes=[dt],
            sized_qty=qty,
            max_notional=qty * price,
        )

    return RiskDecision(
        signal_id=signal.signal_id,
        symbol=signal.symbol,
        side=side,
        approved=True,
        reason_codes=[RiskReasonCode.APPROVED, RiskReasonCode.NOTIONAL_CAP],
        sized_qty=qty,
        max_notional=qty * price,
        limit_price=price,
    )


def evaluate_signals(
    signals: list[MarketSignal],
    portfolio: PortfolioSnapshot,
    config: RiskConfig,
    *,
    circuit_open: bool = False,
    min_confidence: float = 0.0,
) -> list[RiskDecision]:
    """
    Evaluate all signals sequentially, simulating portfolio updates for approved buys
    so max-open-positions / exposure compound correctly within a run.
    """
    # Working copy of portfolio for intra-run accounting
    working = portfolio.model_copy(deep=True)
    decisions: list[RiskDecision] = []
    open_circuit = circuit_open or circuit_breakers.is_circuit_open(working, config)

    for signal in signals:
        decision = evaluate_signal(
            signal,
            working,
            config,
            circuit_open=open_circuit,
            min_confidence=min_confidence,
        )
        decisions.append(decision)
        if decision.approved and signal.side == SignalSide.BUY:
            # Simulate fill for subsequent checks in this batch
            notional = decision.max_notional
            working.cash -= notional
            working.buying_power = working.cash
            existing = working.position_for(signal.symbol)
            px = decision.limit_price or signal.price_hint or 0.0
            if existing:
                existing.quantity += decision.sized_qty
                existing.market_value = existing.quantity * px
                existing.shares_available_for_sells = existing.quantity
            else:
                from sato.models.account import Position

                working.positions.append(
                    Position(
                        symbol=signal.symbol.upper(),
                        quantity=decision.sized_qty,
                        average_cost=px,
                        market_value=notional,
                        shares_available_for_sells=decision.sized_qty,
                    )
                )
            working.equity = working.cash + sum(p.market_value for p in working.positions)
        elif decision.approved and signal.side == SignalSide.SELL:
            pos = working.position_for(signal.symbol)
            if pos:
                px = decision.limit_price or signal.price_hint or 0.0
                working.cash += decision.sized_qty * px
                working.buying_power = working.cash
                pos.quantity -= decision.sized_qty
                pos.shares_available_for_sells = pos.quantity
                if pos.quantity <= 1e-9:
                    working.positions = [
                        p for p in working.positions if p.symbol.upper() != signal.symbol.upper()
                    ]
                working.equity = working.cash + sum(
                    p.market_value for p in working.positions
                )
                working.day_trades_used += 1

    return decisions
