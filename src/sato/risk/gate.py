"""Deterministic risk gate — evaluate and size MarketSignals."""

from __future__ import annotations

from sato.config import RiskConfig
from sato.models.account import PortfolioSnapshot
from sato.models.risk import RiskDecision, RiskReasonCode
from sato.models.signals import MarketSignal, SignalSide
from sato.risk import circuit_breakers, limits, sizing


def _atr_from_signal(signal: MarketSignal) -> tuple[float | None, float | None]:
    feats = signal.features or {}
    atr = feats.get("atr")
    atr_pct = feats.get("atr_pct")
    try:
        atr_f = float(atr) if atr is not None else None
    except (TypeError, ValueError):
        atr_f = None
    try:
        atr_pct_f = float(atr_pct) if atr_pct is not None else None
    except (TypeError, ValueError):
        atr_pct_f = None
    return atr_f, atr_pct_f


def evaluate_signal(
    signal: MarketSignal,
    portfolio: PortfolioSnapshot,
    config: RiskConfig,
    *,
    circuit_open: bool = False,
    min_confidence: float = 0.0,
    would_be_day_trade: bool | None = None,
    returns_by_symbol: dict[str, list[float]] | None = None,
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

    corr = limits.check_correlation(signal, portfolio, config, returns_by_symbol)
    if corr:
        return RiskDecision(
            signal_id=signal.signal_id,
            symbol=signal.symbol,
            side=side,
            approved=False,
            reason_codes=[corr],
        )

    if signal.side == SignalSide.BUY:
        atr, atr_pct = _atr_from_signal(signal)
        qty, notional, size_notes = sizing.size_shares(
            equity=portfolio.equity,
            price=price,
            config=config,
            atr=atr,
            atr_pct=atr_pct,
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

        name_cap = limits.check_max_name_pct(portfolio, signal, notional, config)
        if name_cap:
            return RiskDecision(
                signal_id=signal.signal_id,
                symbol=signal.symbol,
                side=side,
                approved=False,
                reason_codes=[name_cap],
                sized_qty=qty,
                max_notional=notional,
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

    # Intent-aware: only count as day trade when caller says so (same-day round trip)
    dt_flag = True if would_be_day_trade is None else would_be_day_trade
    dt = circuit_breakers.check_day_trade_limit(
        portfolio, config, would_be_day_trade=dt_flag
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


def _signal_priority(signal: MarketSignal) -> float:
    feats = signal.features or {}
    score = feats.get("score")
    try:
        score_f = float(score) if score is not None else 0.0
    except (TypeError, ValueError):
        score_f = 0.0
    return signal.confidence * (1.0 + abs(score_f))


def _apply_fill(
    working: PortfolioSnapshot,
    signal: MarketSignal,
    decision: RiskDecision,
    *,
    count_day_trade: bool,
) -> None:
    if decision.approved and signal.side == SignalSide.BUY:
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
            working.equity = working.cash + sum(p.market_value for p in working.positions)
            if count_day_trade:
                working.day_trades_used += 1


def evaluate_signals(
    signals: list[MarketSignal],
    portfolio: PortfolioSnapshot,
    config: RiskConfig,
    *,
    circuit_open: bool = False,
    min_confidence: float = 0.0,
    day_trade_symbols: set[str] | None = None,
    returns_by_symbol: dict[str, list[float]] | None = None,
    budgeted: bool = True,
) -> list[RiskDecision]:
    """
    Evaluate signals with intra-run portfolio simulation.

    When `budgeted` is True, buy candidates are ordered by confidence×score and
    lower-priority buys that fail remaining budget are marked BUDGET_SKIPPED.
    """
    working = portfolio.model_copy(deep=True)
    open_circuit = circuit_open or circuit_breakers.is_circuit_open(working, config)
    dt_syms = {s.upper() for s in (day_trade_symbols or set())}

    # Preserve original order for output; process sells first, then ranked buys
    indexed = list(enumerate(signals))
    sells = [(i, s) for i, s in indexed if s.side == SignalSide.SELL]
    buys = [(i, s) for i, s in indexed if s.side == SignalSide.BUY]
    if budgeted:
        buys.sort(key=lambda pair: _signal_priority(pair[1]), reverse=True)

    decisions_by_idx: dict[int, RiskDecision] = {}

    for i, signal in sells:
        would_dt = signal.symbol.upper() in dt_syms if day_trade_symbols is not None else True
        decision = evaluate_signal(
            signal,
            working,
            config,
            circuit_open=open_circuit,
            min_confidence=min_confidence,
            would_be_day_trade=would_dt,
            returns_by_symbol=returns_by_symbol,
        )
        decisions_by_idx[i] = decision
        _apply_fill(working, signal, decision, count_day_trade=would_dt)

    for i, signal in buys:
        decision = evaluate_signal(
            signal,
            working,
            config,
            circuit_open=open_circuit,
            min_confidence=min_confidence,
            returns_by_symbol=returns_by_symbol,
        )
        decisions_by_idx[i] = decision
        if decision.approved:
            _apply_fill(working, signal, decision, count_day_trade=False)
        elif budgeted and RiskReasonCode.MAX_OPEN_POSITIONS in decision.reason_codes:
            decisions_by_idx[i] = decision.model_copy(
                update={
                    "reason_codes": [RiskReasonCode.BUDGET_SKIPPED],
                    "notes": "Skipped after higher-priority buys filled the book",
                }
            )
        elif budgeted and RiskReasonCode.GROSS_EXPOSURE in decision.reason_codes:
            decisions_by_idx[i] = decision.model_copy(
                update={
                    "reason_codes": [RiskReasonCode.BUDGET_SKIPPED],
                    "notes": "Skipped: remaining gross budget exhausted",
                }
            )

    return [decisions_by_idx[i] for i in range(len(signals))]
