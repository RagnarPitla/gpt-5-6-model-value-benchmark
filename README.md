# Frontier Models Must Earn Their Cost

This reproducible GitHub Copilot CLI benchmark compares GPT-5.6 Sol, Terra, Luna,
GPT-5.5, and Claude Opus 4.8 across four coding and computer-use projects.

**Final dataset:** 104 included attempts, 64 model-effort cells, 68,449,587 recorded
tokens, 40 preregistered replication attempts, and 104/104 model-blind reviews.

Open the final interactive article at [`article/index.html`](article/index.html).

## Measured conclusion

The original thesis was **partially supported**:

- GPT-5.6 Luna medium matched Claude Opus 4.8 high at 100/100 on the difficult
  concurrency repair, with a $0.1475 versus $0.8382 median token cost.
- GPT-5.6 Luna medium scored 92.22/100 across all three durable-webhook attempts
  at a $0.1254 median token cost.
- Claude Opus 4.8 was the only family to qualify on browser reconciliation.
  Opus xhigh scored 94/100 in all three attempts; all 16 tested GPT browser
  attempts failed the qualification gate.
- No route qualified on the task labelled routine. GPT-5.6 Sol max led at
  87.33/100, but all three attempts retained critical hidden parser failures.

The practical rule is to route by task shape and verification cost, not by a
permanent model hierarchy.

## Projects

1. Ledger Lens: deterministic CSV and financial reporting
2. Webhook Workbench: durable retries, persistence, and concurrency
3. Incremental Graph: cache invalidation and concurrency debugging
4. Browser Reconciliation: visible computer use plus resilient Playwright automation

## Evidence and reproducibility

Every included attempt preserves its prompt, hashes, patch, final source archive,
public tests, private evaluation outcome, policy audit, duration, cost estimate,
and blind-review score. Failed, timed-out, and policy-violating attempts remain
in the dataset.

The local audit workspace also retains raw CLI transcripts and OpenTelemetry
spans. They are intentionally excluded from the public repository because they
can contain system and tool context. Their derived token, timing, routing, and
cost fields remain in each `run.json` and in the final analysis.

An integrity audit quarantined 32 contaminated P2/P4 v1 attempts and reran every
affected cell under the corrected v2 campaign. The effective lineage is recorded
in [`campaign/effective-campaign.json`](campaign/effective-campaign.json).

Regenerate the derived outputs:

```bash
python3 scripts/benchmark.py aggregate
python3 scripts/analyze_results.py
python3 scripts/build_article.py
python3 -m unittest discover -s tests -v
```

Primary files:

- [`results/analysis.json`](results/analysis.json): final analysis and publication gates
- [`results/runs.csv`](results/runs.csv): one row per included attempt
- [`campaign/freeze.json`](campaign/freeze.json): frozen input and harness hashes
- [`campaign/replication-plan.json`](campaign/replication-plan.json): preregistered replications
- [`campaign/contamination-report.json`](campaign/contamination-report.json): integrity correction
- [`research/model-research.json`](research/model-research.json): provider claims, quotes, and pricing
