# Book rules as testable hypotheses on the trade tape

Each feature in `launchguard/research/study.py` that comes from the books, the rule behind it, the
direction the books predict for a long trade, and the cards it rests on (ids from `knowledge/cards`).
Compiled by the librarian agent from the concept cards; the cards paraphrase the books and the page
text itself was not re-read for this table. Directions are hypotheses - the study decides.

| Feature | Rule | Predicted | Cards |
|---|---|---|---|
| `vwap_dev`, `vwap_cross` | Above VWAP buyers control; buy near it, not far above; repeated crossings are chop | slightly above best, far above and below worse; more crossings worse | aziz_daytrade-060, -061, -051, -024 |
| `rel_vol` | Trade only on volume well above the instrument's own norm; volume peaking late is exhaustion | higher better only with rising price | aziz_daytrade-021, -029, -067, -054; brooks_ranges-p1-008, -019 |
| `pole`, `pullback_frac`, `secs_since_peak`, `above_flag_high` | Bull flag: strong pole, shallow pause, buy the break of the pause high; first or second flag only | big pole + small pullback + break better; deep pullback worse | aziz_daytrade-052, -053; brooks_ranges-p1-029, -083, -008; brooks_ranges-p2-070 |
| `up_bar_frac`, `nodip_run` | Buying pressure: most bars close up and do not dip below the prior close | higher better; extreme late runs are climactic | brooks_ranges-p2-028; brooks_ranges-p1-033, -045, -008 |
| `big_bar_retrace`, `big_bar_late` | The largest bar late in a move without follow-through is exhaustion; early with follow-through is strength | late + retraced worse | brooks_ranges-p1-017, -044, -088, -026 |
| `tightness` | Tight range high in the move is a continuation flag; tight mid-range chop is no trade | tight after a pole better | brooks_ranges-p2-028, -026, -014; brooks_ranges-p1-086 |

Where the books disagree: Aziz says never enter while price is still vertical (aziz_daytrade-051); Brooks
says a confirmed urgent spike can be bought at market with reduced size (brooks_ranges-p1-033,
brooks_ranges-p2-082). `secs_since_peak` and `pullback_frac` let the data choose.

Considered and left out: opening-range breakout (aziz_daytrade-066 says not for low float); two-legged
pullback, failed tests of the high and measured-move headroom (each needs a swing-size parameter, and
every extra tunable weakens the test).

Risk rules that bear on the simulation:
- Reward:risk 2:1 (+50% / -25%) meets every book's floor (aziz_daytrade-012, dunford_priceaction-030,
  pryor_charting-021, brooks_ranges-p2-053); break-even win rate is about one in three before costs.
- All five books place the stop at structure or by volatility, not at a fixed percentage
  (aziz_daytrade-052, brooks_ranges-p1-020, pryor_charting-005, -012). A structure stop is an untested
  alternative, not yet in the study.
- Position size is risk budget / stop distance at 1-2% of equity (aziz_daytrade-014, -015,
  dunford_priceaction-036, pryor_charting-010), total open risk capped near 4-5%.
- A daily loss limit is required (dunford_priceaction-039); the paper account has one, the study does not need one.

Transfer risk, from the cards themselves: the rules were written for liquid stocks and futures on bars of
minutes. Aziz rejects low-float manipulated names outright (aziz_daytrade-025, -016) and rates bull-flag
momentum the hardest setup to control risk in (aziz_daytrade-085). Fabozzi's evidence says an asset that
cannot be shorted is priced by its most optimistic buyers and later underperforms (fabozzi_short-p1-027,
fabozzi_short-p2-002, -048) - measured over months on IPOs, so unproven here too. No card covers bonding
curves, bots, or rug pulls.
