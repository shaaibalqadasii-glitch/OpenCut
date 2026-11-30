export const meta = {
  name: 'trading-desk',
  description: 'Full desk review of the tape study: data quality, study run, independent challenge, book check, risk sizing, one verdict',
  whenToUse: 'Answer "does the strategy make money?" with the whole team. Run after enough tape is collected (python3 -m launchguard tape-stats).',
  phases: [
    { title: 'Data', detail: 'counts per filter, gaps, sample size' },
    { title: 'Study', detail: 'fit, select threshold, test once' },
    { title: 'Challenge', detail: 'independent reviewer tries to break the result' },
    { title: 'Books and risk', detail: 'do the books agree; what size survives a losing streak' },
  ],
}

const DATA = { type: 'object', properties: {
  hours: { type: 'number' }, tokens_seen: { type: 'number' }, tokens_usable: { type: 'number' },
  decision_rows: { type: 'number' }, gaps: { type: 'number' }, concerns: { type: 'array', items: { type: 'string' } } },
  required: ['hours', 'tokens_usable', 'decision_rows', 'concerns'] }
const STUDY = { type: 'object', properties: {
  verdict: { type: 'string' }, test_trades: { type: 'number' }, test_mean_ret: { type: 'number' },
  test_ci_low: { type: 'number' }, test_ci_high: { type: 'number' }, baseline_test_mean_ret: { type: 'number' },
  top_weights: { type: 'array', items: { type: 'string' } }, notes: { type: 'array', items: { type: 'string' } } },
  required: ['verdict', 'notes'] }
const CHALLENGE = { type: 'object', properties: {
  stands: { type: 'boolean' }, defects: { type: 'array', items: { type: 'string' } } }, required: ['stands', 'defects'] }

phase('Data')
const data = await agent(
  'Follow your instructions for a data-quality report on trading/data/tape.db. Do not start or stop a collector. Give counts for each filter between raw tape and study rows (the study rows come from launchguard.research.study.build_dataset).',
  { label: 'data', agentType: 'trading-data-engineer', schema: DATA })

phase('Study')
const study = await agent(
  'Run `cd trading && python3 -m launchguard study` and report from trading/data/study_report.json. Copy numbers exactly. If the verdict is insufficient_data, say how many more usable tokens are needed and stop there. Data engineer report for context: ' + JSON.stringify(data),
  { label: 'study', agentType: 'trading-quant-researcher', schema: STUDY })

if (!study || study.verdict === 'insufficient_data') {
  return { data, study, verdict: 'insufficient_data' }
}

phase('Challenge')
const challenge = await agent(
  'You are an independent reviewer with no stake in the result. A study in trading/launchguard/research/study.py (protocol in its docstring; data access in research/tape.py) reported: ' + JSON.stringify(study) + '. Try to break it. Check for look-ahead in features, selection that depends on the future, simulation errors that favour the trade, and whether the test part was used more than once. Read the code and, if useful, recompute a number with a short read-only script. Do not edit files. Set stands=false if you find a defect that could change the sign of the result; list each defect with file:line.',
  { label: 'challenge', schema: CHALLENGE })

phase('Books and risk')
const [books, risk] = await parallel([
  () => agent('A model fitted on minute-old token launches put the most weight on these features: ' + JSON.stringify(study.top_weights || []) + '. For each, say whether the trading books support the direction, contradict it, or are silent, citing card ids. Add a one-line warning where a rule was written for liquid stocks.',
    { label: 'books', agentType: 'trading-librarian' }),
  () => agent('A simulated strategy has this out-of-sample result: ' + JSON.stringify(study) + ' with a fixed -25% stop and +50% target, one trade per token. Using the risk rules in the knowledge web, state the largest fraction of the paper account to risk per trade so that 10 consecutive losses cost under 10% of equity, and whether the result justifies trading the paper account at all. Do not change any settings.',
    { label: 'risk', agentType: 'trading-risk-officer' }),
])

const verdict = challenge && challenge.stands === false ? 'withdrawn_after_challenge' : study.verdict
return { verdict, data, study, challenge, books, risk }
