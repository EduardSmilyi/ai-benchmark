---
id: long-context
title: Long-context retrieval (needle in a haystack)
timeout_min: 20
tags: [context]
generator: needle
context_tokens: 32000
needle_depth: 0.35
needles: ["The secret project code name is AMBER-FALCON-7731.", "The emergency vault code was changed to 4417 on a Tuesday.", "Ola from the harbour authority keeps a grey parrot named Bismarck."]
---
## Prompt
Below is a long collection of unrelated log notes. Read all of it, then answer the questions at the end.

<notes>
{haystack}
</notes>

Questions — answer with a JSON object with keys "code_name", "vault_code", "parrot_name" and "parrot_owner". If something is not in the notes, use null.

## Expected
{"code_name": "AMBER-FALCON-7731", "vault_code": "4417", "parrot_name": "Bismarck", "parrot_owner": "Ola"}

## Rubric
2.5 points per correct field. Invented values for facts that are in the text count as wrong.

## Checks
```json
[
  {"type": "json", "label": "code name", "equals": {"code_name": "AMBER-FALCON-7731"}},
  {"type": "json", "label": "vault code", "equals": {"vault_code": "4417"}},
  {"type": "json", "label": "parrot name", "equals": {"parrot_name": "Bismarck"}},
  {"type": "regex", "label": "parrot owner", "pattern": "\"parrot_owner\"\\s*:\\s*\"Ola"}
]
```
