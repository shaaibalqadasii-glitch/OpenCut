export const meta = {
  name: 'trading-launch-review',
  description: 'Radar sweep, on-chain scan of the best candidates, book-based playbook and a skeptical review of every verdict',
  whenToUse: 'Run a full reviewed pass over fresh Solana launches with the LaunchGuard tools. Optional args: {mints: [..], maxTokens: 3}',
  phases: [
    { title: 'Radar', detail: 'list fresh tokens that clear the SHIELD market gate' },
    { title: 'Scan', detail: 'on-chain analysis and ORB score per token' },
    { title: 'Playbook', detail: 'what the books say about each situation' },
    { title: 'Challenge', detail: 'skeptic tries to overturn each verdict' },
  ],
}

const maxTokens = (args && args.maxTokens) || 3
let mints = (args && args.mints) || null

if (!mints) {
  phase('Radar')
  const radar = await agent(
    'In the repository, run `cd trading && python3 -m launchguard radar`. Return the mint addresses of tokens whose gate result is "qualified", highest 1h volume first. To get mints, call the launchguard MCP tool radar_latest if available, otherwise run `cd trading && python3 -c "from launchguard.mcp_server import t_radar; import json; print(json.dumps(t_radar({})))"`. Return at most ' + maxTokens + ' tokens.',
    { label: 'radar', schema: { type: 'object', properties: { tokens: { type: 'array', items: { type: 'object', properties: { mint: { type: 'string' }, symbol: { type: 'string' } }, required: ['mint', 'symbol'] } } }, required: ['tokens'] } })
  mints = ((radar && radar.tokens) || []).map(t => t.mint)
  if (mints.length > maxTokens) {
    log('radar returned ' + mints.length + ' tokens; reviewing only the first ' + maxTokens)
    mints = mints.slice(0, maxTokens)
  }
}
if (!mints.length) {
  log('no token cleared the market gate; nothing to scan')
  return { reviewed: [] }
}

const REPORT = { type: 'object', properties: {
  mint: { type: 'string' }, symbol: { type: 'string' }, score: { type: 'number' }, passed: { type: 'boolean' },
  coverage: { type: 'number' }, flags: { type: 'array', items: { type: 'string' } },
  summary: { type: 'string' } }, required: ['mint', 'score', 'passed', 'coverage', 'flags', 'summary'] }
const VERDICT = { type: 'object', properties: {
  verdict: { type: 'string', enum: ['pass', 'fail', 'provisional'] }, overturned: { type: 'boolean' },
  reasons: { type: 'array', items: { type: 'string' } } }, required: ['verdict', 'overturned', 'reasons'] }

const reviewed = await pipeline(
  mints,
  mint => agent(
    'Run `cd trading && python3 -m launchguard scan ' + mint + ' --tx-budget 120` and report the result. Copy score, passed, coverage and flags exactly from the JSON output. In `summary`, state the two or three metrics that decide the outcome (top10_pct, largest_cluster_pct, block_dump_decline, dev figures) with their values. If the command fails, report score 0, passed false, coverage 0 and put the error in flags.',
    { label: 'scan:' + mint.slice(0, 6), phase: 'Scan', schema: REPORT, agentType: 'trading-launch-analyst' }),
  (report, mint) => agent(
    'A token scan produced this report: ' + JSON.stringify(report) + '. Using the knowledge web (kb_search, or `cd trading && python3 -m launchguard kb-search <words>`), find the 3 most relevant rules from the books for this situation: how to enter or why to stay out, where the stop belongs, and how to size. Return them as short lines, each ending with the card id.',
    { label: 'books:' + mint.slice(0, 6), phase: 'Playbook', agentType: 'trading-librarian' })
    .then(playbook => ({ report, playbook })),
  (r, mint) => agent(
    'Act as a skeptic. Report: ' + JSON.stringify(r.report) + '. Decide the verdict independently. Rules: coverage below 0.6 can never be "pass" (use "provisional" or "fail"); any flag starting with cluster_controls, one_operator_can_dump, dev_holds or bundled_launch is "fail"; a score is about holder structure only and says nothing about future price. Set overturned=true if your verdict differs from passed=' + r.report.passed + '. If uncertain, do not pass it.',
    { label: 'challenge:' + mint.slice(0, 6), phase: 'Challenge', schema: VERDICT })
    .then(v => ({ mint, report: r.report, playbook: r.playbook, review: v }))
)

return { reviewed: reviewed.filter(Boolean) }
