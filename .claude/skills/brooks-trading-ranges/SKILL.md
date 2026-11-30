---
name: brooks-trading-ranges
description: Read a price chart bar by bar and plan a trade the way Al Brooks does in "Trading Price Action - Trading Ranges" - classify trend vs trading range, judge breakout strength, find magnets and measured moves, count pullback legs (high/low 1-4, wedges), pick stop or limit entry, place the protective stop and target, and check the trader's equation. Use when asked to analyse a chart or a described bar sequence, to judge a breakout or pullback, to plan entry / stop / target, to review a taken trade, or for "what does Brooks say about X". Arabic triggers - حلل الشارت، اختراق، نطاق تداول، ارتداد، وقف الخسارة، الهدف، معادلة المتداول.
---

# Brooks: trading ranges, breakouts, pullbacks

Built from a full read of the user's copy of the book (all 32 chapters, seven readers, one per part). The seven files in `references/` hold every definition, 106 setups and about 220 rules and figures, each tagged with its chapter. This file is the procedure; open the reference named in each step for the exact conditions and numbers. Never quote a probability, tick count or ratio from memory - take it from the reference, and say "no figure given" when the book gives none.

## What this skill is and is not

- It is a method for reading a chart and planning a trade with a defined stop, target and probability estimate.
- It is not evidence of profit. Brooks's examples are 5-minute Emini futures and liquid stocks; his percentages are his estimates, not measured statistics. Where the book contradicts itself, the conflict is listed under "Caveats" in each reference - report both sides.
- This project's own test of early pump.fun entries found no edge after costs (`trading/data/study_report.json`). Do not present a Brooks setup on such instruments as a tested edge. Any rule taken from this skill into the LaunchGuard study must be registered in `trading/knowledge/hypotheses.md` before outcomes are read.
- Paper trading and analysis only. This skill never places an order.

## Input needed

Ask for (or read from the data) before answering: instrument and time frame, the last 40-80 bars as OHLC or a chart image, the 20-bar EMA if available, and where the session's open, high and low are. If only a verbal description is given, state which facts you are assuming.

## Procedure

Work through the steps in order and show each answer briefly. Stop at the first step that says "no trade".

### 1. Market state: trend, trading range, or breakout
Look at the whole screen, not the last leg. Urgency (consecutive trend bars, small tails, little overlap, pullbacks that come late and stay small) marks a trend; overlap, dojis, reversals every few bars and a flat EMA mark a range. If you cannot decide, it is a trading range. A strong spike that is still below highs on the left side is probably a range leg.
References: `01-foundations.md` (signs of strength), `05-trading-ranges.md` (range, tight range, barbwire).

### 2. If something is breaking out, grade it
Use the strong/weak checklist in `02-breakouts.md`. Default expectation: most breakout attempts and most reversal attempts fail (the book's figure is about 80% in Part II-IV), so bet on failure unless the breakout is clearly strong. A strong breakout is traded with - at the market for a small size, or on the first pullback. A failed breakout that then fails to reverse is a breakout pullback, a second entry with the breakout.

### 3. Magnets and targets
Mark what price is likely to reach: measured moves (leg 1 = leg 2, spike height, range height, measuring gap), prior swing points, the EMA, trend and channel lines, earlier signal bars. A magnet is a destination and a place to take profit; alone it is never a reason to fade.
Reference: `03-magnets-pullbacks.md`.

### 4. Find the setup
- Trend: wait for a pullback and count its legs. First pullback in a strong spike - high 1 / low 1. Ordinary trend - two-legged pullback, high 2 / low 2, best at the EMA. Third push - wedge flag. Twenty gap bars, first moving average gap bar and double bottom bull flag / double top bear flag are the other with-trend entries. A count alone never justifies a trade.
- Trading range: buy low, sell high, scalp. Fade second entries and failed breakouts at the extremes; do nothing in the middle. In a tight range or barbwire do not trade until a breakout fails or pulls back.
- Triangle or other breakout-mode pattern: wait for the breakout.
References: `04-bar-counting.md`, `05-trading-ranges.md`, `03-magnets-pullbacks.md`.

### 5. Two reasons
Require two independent reasons for the trade. One is enough only for the three exceptions listed in `07-orders-management.md` (ch. 26): a pullback in a strong trend not following a climax or final flag, a trend line overshoot with a good reversal bar, or a second entry.

### 6. Entry order
Stop entry one tick beyond the signal bar is the default, and the only method for a trader who is not yet consistently profitable. Limit entries that fade a weak signal belong to mature channels and ranges and need more experience. Order type follows phase: stops in spikes, limits in channels and ranges.
Reference: `07-orders-management.md` (ch. 27-28).

### 7. Protective stop
Place it where the premise is wrong - normally beyond the signal bar or the most recent swing, or the far side of the spike for a spike entry - then size the position to that distance. It must be a working order. Do not tighten it to fit the size you want; reduce size instead.
Reference: `07-orders-management.md` (ch. 29).

### 8. Trader's equation
Take the trade only if probability x reward > (1 - probability) x risk, using the target you will really take. Estimate probability the book's way: unsure 50%, looks good 60%, long shot 40%. High probability, large reward and small risk never appear together; if they seem to, the read is wrong. Obvious high-probability setups are scalps; larger moves are lower probability and need reward of at least twice the risk.
Reference: `06-trade-math.md`.

### 9. Management
Decide scalp or swing before entry. Take partial profit at the first magnet, move the stop only when the chart gives a new swing point, and re-ask on every bar: "if I were flat, would I enter here with this stop?" If not, exit. Scale in only with a plan fixed beforehand and total risk no larger than normal; never add against a strong trend.
Reference: `07-orders-management.md` (ch. 29-32).

## Output format

Answer in the user's language with this block, then one or two sentences of reasoning per line that is not obvious:

```
State:        trend up / trend down / trading range / breakout mode  (why)
Setup:        name + reference section (e.g. 04-bar-counting 3.7, ch. 17), or "none"
Reasons:      1) ...  2) ...
Entry:        stop / limit at <price or bar>
Stop:         <price or bar>      Risk: <distance>
Target:       <magnet>            Reward: <distance>
Probability:  40 / 50 / 60 % (Brooks-style estimate, not a measured rate)
Equation:     P x reward vs (1-P) x risk -> take / skip
Do not take if: ...
Caveat:       liquidity, time frame, conflicts in the book that apply
```

If the answer is "no trade", say which step failed. That is a complete and often the correct answer: the book's own position is that most bars are not worth trading.

## Reference map

| File | Covers | Chapters |
|---|---|---|
| `references/01-foundations.md` | terms, signs of strength, bar counting basics, breakout overview | terms, intro, Part I intro |
| `references/02-breakouts.md` | strength checklist, spike entries, failed breakouts, breakout pullbacks and tests, gaps | 1-6 |
| `references/03-magnets-pullbacks.md` | measured moves, magnets, first pullback sequence, double top / bottom flags | 7-12 |
| `references/04-bar-counting.md` | gap bars, inflection times, legs, high / low 1-4, wedges, dueling lines | 13-20 |
| `references/05-trading-ranges.md` | ranges, tight ranges, barbwire, triangles | 21-23 |
| `references/06-trade-math.md` | scalp vs swing, the trader's equation, probability tables | 24-25 |
| `references/07-orders-management.md` | two reasons, stop and limit entries, stops, targets, scaling, traps | 26-32 |

Each reference has the same six sections: core ideas, definitions, setups (context, signal, entry, stop, target, when not, figures), rules of thumb and statistics, common mistakes, caveats.
