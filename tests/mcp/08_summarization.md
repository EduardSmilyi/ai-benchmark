---
id: summarization
title: Summarization under constraints
timeout_min: 10
tags: [writing]
---
## Prompt
Summarize the post-incident report below for a busy CTO.
Constraints: at most 80 words of summary prose, followed by a heading "Action items" with exactly 3 bullet points. Mention the duration of the outage and the root cause.

POST-INCIDENT REPORT — checkout outage, 9 December
At 10:12 CET the checkout service began returning HTTP 503 errors to roughly 70 % of customers. On-call engineers were paged at 10:15 by the latency alert, but the first twenty minutes were spent investigating the payment provider, because the error messages mentioned a timeout talking to the payments gateway. At 10:38 an engineer noticed that internal DNS lookups for the gateway's private endpoint were failing intermittently. The root cause was a change made the previous evening to the internal DNS resolver configuration: a new forwarding rule was added for a partner domain, and a typo in the rule's zone caused the resolver to forward queries for our own payments subdomain to the partner's servers, which answered with NXDOMAIN for about half the queries thanks to their caching behaviour. The change had been reviewed, but the review did not include a test lookup, and the resolver has no automated validation step. The team reverted the forwarding rule at 10:52, caches expired by 10:59, and error rates returned to normal at 10:59, for a total customer impact of 47 minutes. An estimated 3 100 orders failed; about 60 % of those customers retried successfully within the hour. Customer support received 420 tickets. Contributing factors: error messages that pointed to the payment provider rather than name resolution; no dashboard showing resolver errors; DNS changes deployed outside the normal change window; and no canary for resolver configuration. Follow-ups proposed by the team: add automated validation (test lookups of critical names) to the resolver deployment pipeline; add a resolver-error panel and alert; route DNS changes through the standard change window with a canary resolver; improve gateway client errors to distinguish DNS failures from timeouts; and send an apology voucher to affected customers.

## Rubric
Accurate (47 min, DNS forwarding-rule typo, ~3 100 failed orders are the key facts), within limits (≤80 words prose, exactly 3 action-item bullets), prioritized and clear. Penalize invented facts.

## Checks
```json
[
  {"type": "regex", "label": "mentions 47 minutes", "pattern": "47\\s*min"},
  {"type": "regex", "label": "mentions DNS", "pattern": "DNS|resolver"},
  {"type": "regex", "label": "has Action items heading", "pattern": "Action items"},
  {"type": "regex", "label": "exactly 3 bullets after heading", "pattern": "Action items[^\\n]*\\n(\\s*\\n)*(\\s*([-*•]|\\d+[.)])\\s+[^\\n]+\\n?){3}\\s*$", "flags": "i"},
  {"type": "word_count", "label": "total length <= 150 words", "max": 150}
]
```
