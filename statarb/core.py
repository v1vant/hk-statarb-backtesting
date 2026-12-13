"""Small, auditable daily-close backtester for research, not order execution."""
from __future__ import annotations
from dataclasses import dataclass
from math import sqrt, isfinite, log, trunc
from statistics import mean, median, stdev
from typing import Sequence
from datetime import date
from .fees import TaxSchedule

class InsolvencyError(ValueError):
    """Backtest halted because marked equity is no longer positive."""
    def __init__(self, day, stage, equity):
        self.day = day
        self.stage = stage
        self.equity = equity
        super().__init__(f'equity exhausted on {day} ({stage}); backtest stopped')

@dataclass(frozen=True)
class Bar:
    date: str
    x: float
    y: float
    x_shortable: bool = True
    y_shortable: bool = True
    x_dividend: float = 0.0
    y_dividend: float = 0.0
    x_split: float = 1.0
    y_split: float = 1.0
    x_entry_allowed: bool = True
    y_entry_allowed: bool = True
    x_lot: int | None = None
    y_lot: int | None = None
    x_open: float | None = None
    y_open: float | None = None
    x_borrow_limit: float | None = None
    y_borrow_limit: float | None = None
    x_borrow_bps: float | None = None
    y_borrow_bps: float | None = None
    x_recall: bool = False
    y_recall: bool = False
    x_volume: float | None = None
    y_volume: float | None = None
    x_tradable: bool = True
    y_tradable: bool = True
    x_dividend_withholding: float | None = None
    y_dividend_withholding: float | None = None

@dataclass(frozen=True)
class Costs:
    # Approximation per side; set these for the instrument, venue and date.
    commission_bps: float = 0.0
    tax_bps: float = 0.0
    slippage_bps: float = 0.0
    annual_borrow_bps: float = 0.0
    tax_schedule: TaxSchedule | None = None
    specific_borrow_scale: float = 1.0
    x_tax_schedule: TaxSchedule | None = None
    y_tax_schedule: TaxSchedule | None = None
    impact_bps_at_full_volume: float = 0.0
    def __post_init__(self):
        if any(not isfinite(v) or v < 0 for v in (self.commission_bps,self.tax_bps,self.slippage_bps,self.annual_borrow_bps,self.specific_borrow_scale,self.impact_bps_at_full_volume)):
            raise ValueError('costs must be finite and non-negative')
        if any(s is not None and not isinstance(s, TaxSchedule) for s in (self.tax_schedule,self.x_tax_schedule,self.y_tax_schedule)):
            raise ValueError('tax schedules must be TaxSchedule instances')
    @property
    def rate(self):
        if self.impact_bps_at_full_volume or any(s is not None for s in (self.tax_schedule,self.x_tax_schedule,self.y_tax_schedule)):
            raise ValueError('scheduled or volume-dependent costs have no single rate')
        return (self.commission_bps + self.tax_bps + self.slippage_bps) / 10000

    def tax_rates(self, day, leg=None):
        if leg not in (None,'x','y'): raise ValueError('leg must be x or y')
        schedule = self.x_tax_schedule if leg=='x' else self.y_tax_schedule if leg=='y' else None
        if schedule is None: schedule=self.tax_schedule
        if schedule is None: return self.tax_bps, self.tax_bps
        rate = schedule.at(day)
        return rate.buy_bps, rate.sell_bps

    def validate_date(self, day):
        self.tax_rates(day,'x')
        self.tax_rates(day,'y')

    def leg_tax(self, day, leg, signed_notional):
        buy_rate,sell_rate=self.tax_rates(day,leg)
        return (max(signed_notional,0)*buy_rate+max(-signed_notional,0)*sell_rate)/10000

    def trade_costs(self, day, *signed_notionals):
        buy=sum(max(value,0.0) for value in signed_notionals)
        sell=sum(max(-value,0.0) for value in signed_notionals)
        if len(signed_notionals)==2:
            tax=self.leg_tax(day,'x',signed_notionals[0])+self.leg_tax(day,'y',signed_notionals[1])
        elif self.x_tax_schedule is not None or self.y_tax_schedule is not None:
            raise ValueError('leg-specific costs require exactly two notionals')
        else:
            buy_rate,sell_rate=self.tax_rates(day)
            tax=(buy*buy_rate+sell*sell_rate)/10000
        execution=(buy+sell)*(self.commission_bps+self.slippage_bps)/10000
        return buy,sell,tax,execution

@dataclass(frozen=True)
class Config:
    lookback: int = 20
    strategy: str = "spread"
    entry: float = 2.0
    exit: float = 0.5
    gross: float = 1.0
    initial_cash: float = 1_000_000.0
    periods_per_year: int = 252
    lot_x: int | None = None
    lot_y: int | None = None
    stop_z: float | None = None
    max_holding_bars: int | None = None
    cooldown_bars: int = 0
    signal_mode: str = "reversion"
    fill_at: str = "close"
    borrow_day_count: str = "bars"
    max_volume_fraction: float | None = None
    signal_scale: str = "standard"
    signal_lag: int = 1
    max_entry_imbalance: float | None = None
    max_trade_loss: float | None = None
    take_profit: float | None = None
    dividend_withholding: float = 0.0
    def __post_init__(self):
        if type(self.lookback) is not int or self.lookback < 2:
            raise ValueError('lookback must be an integer of at least two')
        if type(self.periods_per_year) is not int or self.periods_per_year < 1:
            raise ValueError('periods_per_year must be a positive integer')
        values=(self.entry,self.exit,self.gross,self.initial_cash)
        if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not isfinite(v) for v in values):
            raise ValueError('entry, exit, gross and initial_cash must be finite numbers')
        if self.strategy not in ('spread', 'ratio') or not (0 <= self.exit < self.entry) or not (0 < self.gross <= 1) or self.initial_cash <= 0:
            raise ValueError('invalid strategy configuration')
        if any(lot is not None and (isinstance(lot, bool) or not isinstance(lot, int) or lot <= 0) for lot in (self.lot_x, self.lot_y)):
            raise ValueError('board lots must be positive integers or None')
        if isinstance(self.dividend_withholding,bool) or not isinstance(self.dividend_withholding,(int,float)) or not isfinite(self.dividend_withholding) or not 0<=self.dividend_withholding<=1:
            raise ValueError('dividend_withholding must be finite and in [0, 1]')
        if self.take_profit is not None and (isinstance(self.take_profit,bool) or not isinstance(self.take_profit,(int,float)) or not isfinite(self.take_profit) or self.take_profit<=0):
            raise ValueError('take_profit must be finite and positive')
        if self.max_trade_loss is not None and (isinstance(self.max_trade_loss,bool) or not isinstance(self.max_trade_loss,(int,float)) or not isfinite(self.max_trade_loss) or not 0 < self.max_trade_loss < 1):
            raise ValueError('max_trade_loss must be finite and in (0, 1)')
        if self.max_entry_imbalance is not None and (isinstance(self.max_entry_imbalance,bool) or not isinstance(self.max_entry_imbalance,(int,float)) or not isfinite(self.max_entry_imbalance) or not 0 <= self.max_entry_imbalance <= 1):
            raise ValueError('max_entry_imbalance must be finite and in [0, 1]')
        if self.max_volume_fraction is not None and (isinstance(self.max_volume_fraction,bool) or not isinstance(self.max_volume_fraction,(int,float)) or not isfinite(self.max_volume_fraction) or not 0 < self.max_volume_fraction <= 1):
            raise ValueError('max_volume_fraction must be finite and in (0, 1]')
        if self.borrow_day_count not in ('bars','calendar'):
            raise ValueError('borrow_day_count must be bars or calendar')
        if self.fill_at not in ('close','open'):
            raise ValueError('fill_at must be close or open')
        if type(self.signal_lag) is not int or self.signal_lag < 1:
            raise ValueError('signal_lag must be a positive integer')
        if self.signal_scale not in ('standard','mad'):
            raise ValueError('signal_scale must be standard or mad')
        if self.signal_mode not in ('reversion','momentum'):
            raise ValueError('signal_mode must be reversion or momentum')
        if self.stop_z is not None and (isinstance(self.stop_z,bool) or not isinstance(self.stop_z,(int,float)) or not isfinite(self.stop_z) or self.stop_z <= self.entry):
            raise ValueError('stop_z must be finite and greater than entry')
        if self.max_holding_bars is not None and (type(self.max_holding_bars) is not int or self.max_holding_bars < 1):
            raise ValueError('max_holding_bars must be a positive integer or None')
        if type(self.cooldown_bars) is not int or self.cooldown_bars < 0:
            raise ValueError('cooldown_bars must be a non-negative integer')

def validate(bars: Sequence[Bar]):
    if len(bars) < 3: raise ValueError('at least three bars required')
    if any(not b.date or not all(isfinite(v) and v > 0 for v in (b.x,b.y)) for b in bars): raise ValueError('prices must be positive and finite')
    if any(any(v is not None and (not isfinite(v) or v <= 0) for v in (b.x_open,b.y_open)) for b in bars): raise ValueError('open prices must be positive and finite')
    if any(any(type(flag) is not bool for flag in (b.x_shortable,b.y_shortable,b.x_entry_allowed,b.y_entry_allowed,b.x_recall,b.y_recall,b.x_tradable,b.y_tradable)) for b in bars): raise ValueError('entry, shortability and recall flags must be booleans')
    if any(any(v is not None and (not isfinite(v) or v < 0) for v in (b.x_borrow_limit,b.y_borrow_limit,b.x_borrow_bps,b.y_borrow_bps)) for b in bars): raise ValueError('borrow limits and rates must be finite and nonnegative')
    if any(any(v is not None and (not isfinite(v) or v < 0) for v in (b.x_volume,b.y_volume)) for b in bars): raise ValueError('volumes must be finite and nonnegative')
    if any(any(v is not None and (isinstance(v,bool) or not isinstance(v,(int,float)) or not isfinite(v) or not 0<=v<=1) for v in (b.x_dividend_withholding,b.y_dividend_withholding)) for b in bars):
        raise ValueError('per-leg dividend withholding must be finite and in [0, 1]')
    if any(any(lot is not None and (type(lot) is not int or lot <= 0) for lot in (b.x_lot,b.y_lot)) for b in bars): raise ValueError('per-bar lots must be positive integers')
    if any(not all(isfinite(v) and v >= 0 for v in (b.x_dividend,b.y_dividend)) or not all(isfinite(v) and v > 0 for v in (b.x_split,b.y_split)) for b in bars):
        raise ValueError('dividends must be finite and nonnegative; split factors must be finite and positive')
    try:
        if any(date.fromisoformat(b.date).isoformat() != b.date for b in bars): raise ValueError
    except ValueError:
        raise ValueError('dates must be ISO YYYY-MM-DD') from None
    if any(a.date >= b.date for a,b in zip(bars,bars[1:])): raise ValueError('dates must be strictly increasing')

def adjusted_prices(bars):
    """Point-in-time forward split adjustment; dividend adjustments are separate."""
    factor_x=factor_y=1.0
    for b in bars:
        factor_x *= b.x_split
        factor_y *= b.y_split
        yield b.x*factor_x, b.y*factor_y


def flat_rows(dates, cash):
    """Daily all-cash rows, used when a fold has no selected strategy or pair."""
    return [{'date':day, 'x_price':None, 'y_price':None, 'x_fill':None, 'y_fill':None,
             'equity_before_trade':cash, 'sizing_date':'', 'sizing_x':None, 'sizing_y':None, 'entry_imbalance':None,
             'equity':cash, 'cash':cash, 'qx':0.0, 'qy':0.0, 'state':0, 'z':None, 'signal_date':'', 'prior_trade_return':None,
             'turnover':0.0, 'buy_notional':0.0, 'sell_notional':0.0, 'fees':0.0,
             'tax':0.0, 'tax_x':0.0, 'tax_y':0.0, 'execution_cost':0.0, 'impact_cost':0.0,
             'borrow':0.0, 'borrow_x':0.0, 'borrow_y':0.0, 'dividend':0.0, 'dividend_withholding':0.0, 'dividend_withholding_x':0.0, 'dividend_withholding_y':0.0,
             'withholding_rate_x':None, 'withholding_rate_y':None,
             'x_split':1.0, 'y_split':1.0, 'reject_reason':'', 'exit_reason':''} for day in dates]


def fit_ols(bars: Sequence[Bar]):
    """Fit y = alpha + beta*x on forward split-adjusted formation data only."""
    validate(bars)
    prices=list(adjusted_prices(bars))
    mx, my = mean(x for x,_ in prices), mean(y for _,y in prices)
    denom = sum((x-mx)**2 for x,_ in prices)
    if denom <= 1e-20: raise ValueError('formation x has zero variance')
    beta = sum((x-mx)*(y-my) for x,y in prices)/denom
    return my-beta*mx, beta

def backtest(bars: Sequence[Bar], alpha: float, beta: float, config: Config = Config(), costs: Costs = Costs(), history: Sequence[Bar] = (), liquidate: bool = False):
    """Signals use prior closes; fills occur at the next open or close. Splits adjust shares.

    history is pre-test data for signal warmup, never traded. The initial test bar
    receives no return before its fill. Open holdings are marked, not liquidated.
    """
    validate(bars)
    costs.validate_date(bars[0].date)  # Fail closed when an applicable schedule starts too late.
    if config.fill_at == 'open' and any(b.x_open is None or b.y_open is None for b in bars):
        raise ValueError('open fills require x_open and y_open on every test bar')
    if history:
        validate(history)
        if history[-1].date >= bars[0].date: raise ValueError('history must precede test')
    if not all(isfinite(v) for v in (alpha,beta)): raise ValueError('invalid model')
    def signal_value(x,y):
        return log(y/x) if config.strategy == "ratio" else y-alpha-beta*x
    spread = [signal_value(x,y) for x,y in adjusted_prices(history)]
    factor_x=factor_y=1.0
    for b in history:
        factor_x *= b.x_split
        factor_y *= b.y_split
    cash=config.initial_cash
    qx=qy=0.0
    state=0
    rows=[]
    previous=None
    entered_at=None
    entry_equity=None
    cooldown_remaining=0
    signal_queue=[]
    for index, b in enumerate(bars):
        # Borrow is charged on prior close short market value for each elapsed bar.
        borrow_x=borrow_y=0.0
        if previous is not None:
            x_rate = costs.annual_borrow_bps if previous.x_borrow_bps is None else previous.x_borrow_bps*costs.specific_borrow_scale
            y_rate = costs.annual_borrow_bps if previous.y_borrow_bps is None else previous.y_borrow_bps*costs.specific_borrow_scale
            fraction = ((date.fromisoformat(b.date)-date.fromisoformat(previous.date)).days/365
                        if config.borrow_day_count == 'calendar' else 1/config.periods_per_year)
            borrow_x=max(-qx*previous.x,0)*x_rate/10000*fraction
            borrow_y=max(-qy*previous.y,0)*y_rate/10000*fraction
        borrow=borrow_x+borrow_y
        cash -= borrow
        # Entitlement belongs to shares held before this bar's close fill.
        # Split factors are new shares per old share; dividend is per new share.
        qx *= b.x_split
        qy *= b.y_split
        factor_x *= b.x_split
        factor_y *= b.y_split
        gross_x,gross_y=qx*b.x_dividend,qy*b.y_dividend
        rate_x=config.dividend_withholding if b.x_dividend_withholding is None else b.x_dividend_withholding
        rate_y=config.dividend_withholding if b.y_dividend_withholding is None else b.y_dividend_withholding
        withholding_x=max(gross_x,0.0)*rate_x; withholding_y=max(gross_y,0.0)*rate_y
        withholding=withholding_x+withholding_y
        dividend=gross_x+gross_y-withholding
        cash += dividend
        fill_x,fill_y=(b.x_open,b.y_open) if config.fill_at == 'open' else (b.x,b.y)
        equity = cash+qx*fill_x+qy*fill_y
        equity_before_trade=equity
        if not isfinite(equity): raise ValueError(f'non-finite equity on {b.date} before fill')
        if equity <= 0: raise InsolvencyError(b.date, 'before_fill', equity)
        computed_z=None
        if len(spread) >= config.lookback:
            window=spread[-config.lookback:]
            if config.signal_scale == 'mad':
                center=median(window)
                scale=1.482602218505602*median(abs(value-center) for value in window)
            else:
                center=mean(window)
                scale=stdev(window)
            if scale > 1e-12: computed_z=(window[-1]-center)/scale
        # The model is fixed at the start of this run. Only signals generated
        # after that point enter the queue, avoiding a retrospective model fit.
        source=previous if previous is not None else (history[-1] if history else None)
        computed_date=source.date if computed_z is not None and source is not None else ''
        signal_queue.append((computed_z,computed_date))
        z,signal_date=signal_queue[-config.signal_lag] if len(signal_queue)>=config.signal_lag else (None,'')
        old_state=state
        new_state=state
        exit_reason=''
        reject_reason=''
        prior_trade_return=(rows[-1]['equity']/entry_equity-1) if state and (config.max_trade_loss is not None or config.take_profit is not None) else None
        if state == 0:
            if z is not None:
                direction=1 if config.signal_mode == 'momentum' else -1
                if z >= config.entry: new_state=direction
                elif z <= -config.entry: new_state=-direction
            if new_state and cooldown_remaining:
                new_state=0
                reject_reason='cooldown'
        else:
            loss_stop = config.max_trade_loss is not None and prior_trade_return <= -config.max_trade_loss
            profit_target = config.take_profit is not None and prior_trade_return >= config.take_profit
            adverse_stop = (z is not None and config.stop_z is not None and
                            ((state == 1 and z <= -config.stop_z) or
                             (state == -1 and z >= config.stop_z)))
            timed_exit = (config.max_holding_bars is not None and
                          index-entered_at >= config.max_holding_bars)
            if config.signal_mode == 'reversion':
                signal_exit = (z is not None and
                               ((state == 1 and z >= -config.exit) or
                                (state == -1 and z <= config.exit)))
            else:
                signal_exit = (z is not None and
                               ((state == 1 and z <= config.exit) or
                                (state == -1 and z >= -config.exit)))
            recalled = (qx < 0 and b.x_recall) or (qy < 0 and b.y_recall)
            if recalled or loss_stop or profit_target or adverse_stop or timed_exit or signal_exit:
                new_state=0
                exit_reason = 'borrow_recall' if recalled else 'trade_loss_stop' if loss_stop else 'take_profit' if profit_target else 'z_stop' if adverse_stop else 'max_holding' if timed_exit else 'signal'
        # Scheduled final-bar liquidation uses the chosen fill and suppresses entry.
        if liquidate and index == len(bars)-1:
            new_state=0
            if state: exit_reason='fold_end'
            reject_reason=''
        turnover=fee=buy_notional=sell_notional=tax=tax_x=tax_y=execution_cost=impact_cost=0.0
        sizing_date=''
        sizing_x=sizing_y=None
        entry_imbalance=None
        if new_state != state:
            # Both execution modes size entries using only the previous close.
            # Split factors are assumed known before submission.
            if new_state:
                reference=previous if previous is not None else (history[-1] if history else None)
                if reference is None: raise ValueError('entry requires a prior close for sizing')
                size_x,size_y=reference.x/b.x_split,reference.y/b.y_split
                sizing_date,sizing_x,sizing_y=reference.date,size_x,size_y
            else:
                size_x,size_y=fill_x,fill_y
            if config.strategy == "ratio":
                target_y = new_state*equity*config.gross/(2*size_y)
                target_x = -new_state*equity*config.gross/(2*size_x)
            else:
                unit_gross = factor_y*size_y + abs(beta)*factor_x*size_x
                size = equity*config.gross/unit_gross if new_state else 0.0
                target_y = new_state*size*factor_y
                target_x = -new_state*beta*size*factor_x
            if new_state:
                if not b.x_tradable or not b.y_tradable:
                    reject_reason='execution_unavailable'
                elif not b.x_entry_allowed or not b.y_entry_allowed:
                    reject_reason='entry_ineligible'
                elif (target_x < 0 and not b.x_shortable) or (target_y < 0 and not b.y_shortable):
                    reject_reason='short_unavailable'
                lot_x = b.x_lot if b.x_lot is not None else config.lot_x
                lot_y = b.y_lot if b.y_lot is not None else config.lot_y
                if lot_x is not None:
                    target_x=trunc(target_x/lot_x)*lot_x
                if lot_y is not None:
                    target_y=trunc(target_y/lot_y)*lot_y
                if not reject_reason and ((lot_x is not None and target_x == 0) or (lot_y is not None and target_y == 0)):
                    reject_reason='below_board_lot'
                if not reject_reason and config.max_entry_imbalance is not None:
                    nx,ny=target_x*size_x,target_y*size_y
                    gross_reference=abs(nx)+abs(ny)
                    if not all(isfinite(v) for v in (nx,ny,gross_reference)) or gross_reference<=0:
                        raise ValueError(f'invalid entry notional on {b.date}')
                    entry_imbalance=abs(nx+ny)/gross_reference
                    # A relative tolerance prevents rounding noise rejecting exact hedges.
                    if entry_imbalance > config.max_entry_imbalance+1e-12:
                        reject_reason='entry_imbalance'
                if not reject_reason and ((target_x < 0 and b.x_recall) or (target_y < 0 and b.y_recall)):
                    reject_reason='borrow_recall_pending'
                if not reject_reason and ((target_x < 0 and b.x_borrow_limit is not None and -target_x > b.x_borrow_limit) or
                                          (target_y < 0 and b.y_borrow_limit is not None and -target_y > b.y_borrow_limit)):
                    reject_reason='borrow_limit'
                if not reject_reason and config.max_volume_fraction is not None:
                    volume_x,volume_y=reference.x_volume,reference.y_volume
                    if volume_x is None or volume_y is None:
                        reject_reason='volume_unavailable'
                    elif (abs(target_x)>config.max_volume_fraction*volume_x*b.x_split or
                          abs(target_y)>config.max_volume_fraction*volume_y*b.y_split):
                        reject_reason='volume_limit'
                if reject_reason:
                    target_x,target_y=qx,qy
                    new_state=state
            dx,dy=target_x-qx,target_y-qy
            if (dx and not b.x_tradable) or (dy and not b.y_tradable):
                raise ValueError(f'execution unavailable on {b.date} for required exit')
            turnover=abs(dx*fill_x)+abs(dy*fill_y)
            buy_notional,sell_notional,tax,execution_cost=costs.trade_costs(b.date,dx*fill_x,dy*fill_y)
            if costs.impact_bps_at_full_volume and (dx or dy):
                volume_reference=previous if previous is not None else (history[-1] if history else None)
                if volume_reference is None: raise ValueError(f'prior volume required for impact on {b.date}')
                for leg,quantity,price,volume,split in (
                        ('x',dx,fill_x,volume_reference.x_volume,b.x_split),
                        ('y',dy,fill_y,volume_reference.y_volume,b.y_split)):
                    if not quantity: continue
                    prior_volume=volume*split if volume is not None else None
                    if prior_volume is None or not isfinite(prior_volume) or prior_volume<=0:
                        raise ValueError(f'positive prior volume required for {leg} impact on {b.date}')
                    impact_cost += abs(quantity*price)*costs.impact_bps_at_full_volume/10000*sqrt(abs(quantity)/prior_volume)
                if not isfinite(impact_cost): raise ValueError(f'impact cost overflow on {b.date}')
                execution_cost += impact_cost
            tax_x=costs.leg_tax(b.date,'x',dx*fill_x)
            tax_y=costs.leg_tax(b.date,'y',dy*fill_y)
            fee=tax+execution_cost
            cash -= dx*fill_x+dy*fill_y+fee
            qx,qy=target_x,target_y
            state=new_state
            # Fill-time equity must remain positive before any subsequent
            # intraday close movement can change the marked account value.
            equity_after_fill=equity_before_trade-fee
            if not isfinite(equity_after_fill): raise ValueError(f'non-finite equity on {b.date} after fill')
            if equity_after_fill <= 0: raise InsolvencyError(b.date, 'after_fill', equity_after_fill)
        if old_state == 0 and state != 0:
            entered_at=index
            entry_equity=equity_before_trade
            cooldown_remaining=0
        elif old_state != 0 and state == 0:
            entered_at=None
            entry_equity=None
            cooldown_remaining=config.cooldown_bars
        elif old_state == 0 and state == 0 and cooldown_remaining:
            cooldown_remaining -= 1
        equity=cash+qx*b.x+qy*b.y
        if not isfinite(equity): raise ValueError(f'non-finite equity on {b.date} after fill or mark')
        if equity <= 0: raise InsolvencyError(b.date, 'after_fill_or_mark', equity)
        rows.append({'date':b.date,'x_price':b.x,'y_price':b.y,'x_fill':fill_x,'y_fill':fill_y,'equity_before_trade':equity_before_trade,'sizing_date':sizing_date,'sizing_x':sizing_x,'sizing_y':sizing_y,'entry_imbalance':entry_imbalance,'equity':equity,'cash':cash,'qx':qx,'qy':qy,'state':state,'z':z,'signal_date':signal_date,'prior_trade_return':prior_trade_return,'turnover':turnover,'buy_notional':buy_notional,'sell_notional':sell_notional,'fees':fee,'tax':tax,'tax_x':tax_x,'tax_y':tax_y,'execution_cost':execution_cost,'impact_cost':impact_cost,'borrow':borrow,'borrow_x':borrow_x,'borrow_y':borrow_y,'dividend':dividend,'dividend_withholding':withholding,'dividend_withholding_x':withholding_x,'dividend_withholding_y':withholding_y,'withholding_rate_x':rate_x,'withholding_rate_y':rate_y,'x_split':b.x_split,'y_split':b.y_split,'reject_reason':reject_reason,'exit_reason':exit_reason})
        spread.append(signal_value(b.x*factor_x,b.y*factor_y))
        previous=b
    return rows

def metrics(rows, initial_cash=1_000_000.0, periods_per_year=252):
    if not rows: raise ValueError('empty result')
    values=[initial_cash]+[r['equity'] for r in rows]
    returns=[b/a-1 for a,b in zip(values,values[1:])]
    vol=stdev(returns)*sqrt(periods_per_year) if len(returns)>1 else 0.0
    peak=initial_cash
    drawdown=0.0
    for value in values[1:]:
        peak=max(peak,value)
        drawdown=min(drawdown,value/peak-1)
    return {'total_return':values[-1]/initial_cash-1,'annualized_volatility':vol,'sharpe':mean(returns)*periods_per_year/vol if vol else None,'max_drawdown':drawdown,'turnover':sum(r['turnover'] for r in rows),'fees':sum(r['fees'] for r in rows),'tax':sum(r.get('tax',0.0) for r in rows),'tax_x':sum(r.get('tax_x',0.0) for r in rows),'tax_y':sum(r.get('tax_y',0.0) for r in rows),'execution_cost':sum(r.get('execution_cost',0.0) for r in rows),'impact_cost':sum(r.get('impact_cost',0.0) for r in rows),'borrow':sum(r['borrow'] for r in rows),'dividends':sum(r.get('dividend',0.0) for r in rows),'dividend_withholding':sum(r.get('dividend_withholding',0.0) for r in rows),'dividend_withholding_x':sum(r.get('dividend_withholding_x',0.0) for r in rows),'dividend_withholding_y':sum(r.get('dividend_withholding_y',0.0) for r in rows)}
