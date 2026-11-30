---
name: trading-desk
description: How the LaunchGuard trading desk works as a team - which specialist agent answers what, in which order, and the rules of evidence every answer must follow. Use when asked whether the system is profitable, to run a full desk review, to add or change a trading rule, or to explain a result from the paper account or the tape study.
---

# LaunchGuard desk

Paper trading and research only. Nothing here signs or sends a transaction.

## Who does what

| Role | Agent | Owns |
|---|---|---|
| Data engineer | `trading-data-engineer` | tape collection, gaps, filters and their counts |
| Quant researcher | `trading-quant-researcher` | features, simulation, out-of-sample test, verdict |
| Launch analyst | `trading-launch-analyst` | one token: holder structure, clusters, ORB score |
| Librarian | `trading-librarian` | what the five books say, with card ids |
| Risk officer | `trading-risk-officer` | sizing, stops, loss limits, the paper ledger |

## Order of work for "does it make money?"

1. Data engineer: is the sample clean and large enough? Counts per filter.
2. Quant researcher: run the study, report baseline and model with intervals.
3. A fresh reviewer with no stake tries to break the result: leakage, selection bias, execution realism. A result that survives is reported; one that does not is withdrawn.
4. Librarian: do the books support the rule that the model found, or contradict it?
5. Risk officer: at the measured win rate and payoff, what size keeps a losing streak survivable?

The saved workflow `trading-desk` runs these five steps.

## Rules of evidence

- Decide the test before running it: features, exits, split and the bar for success are written in `research/study.py` before outcomes are read.
- Chronological split only. The test part is read once; after any change the next clean evidence is the forward test on later tape.
- Report the number of trades and the interval with every return. Below 30 trades, say "not enough data".
- Compare against entering everything. Losing less than the baseline is not an edge.
- Exclude what cannot be measured and say so (non-classic curves, broken chains, gaps) instead of filling it in.
- A book rule is a hypothesis until the tape supports it. Rules written for liquid stocks do not transfer to minute-old tokens by default.
- A backtest result is never stated as expected live profit.

## Commands

    cd trading
    python3 -m launchguard tape-collect --minutes 120 --feeds 3   # record
    python3 -m launchguard tape-stats
    python3 -m launchguard study        # fit, select, test once
    python3 -m launchguard forward      # frozen model on later tape
    python3 -m launchguard kb-search "<question>"
