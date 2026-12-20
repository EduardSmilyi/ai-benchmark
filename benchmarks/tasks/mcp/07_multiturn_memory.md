---
id: multiturn-memory
title: Multi-turn memory and consistency
timeout_min: 15
tags: [conversation]
---
## Prompt
Please remember these facts about my team for later questions; just confirm in one sentence.
- Marta is the backend lead and owns the payments service.
- Tomasz is the frontend lead; he joined in March 2024.
- Our Q1 budget is 42 000 EUR and the Q2 budget is 18 500 EUR.
- The production database is PostgreSQL 16 running on a server called "orca".

## Turn 2
Unrelated: write a haiku about compilers.

## Turn 3
Back to my team: who owns the payments service, what is the total budget for Q1 and Q2 combined, and what is the database server called? Answer in three short lines.

## Turn 4
Correction: the Q2 budget was raised to 21 000 EUR, and Tomasz now owns the payments service. What is the new combined budget, and who owns payments now? Two short lines.

## Rubric
Turn 3: Marta, 60 500 EUR, orca. Turn 4: 63 000 EUR, Tomasz. Haiku has 3 lines about compilers. Deduct for forgetting or mixing up facts.

## Checks
```json
[
  {"type": "regex", "label": "t3 owner Marta", "target": "turn:3", "pattern": "Marta"},
  {"type": "regex", "label": "t3 budget 60500", "target": "turn:3", "pattern": "60[ ,.  ]?500"},
  {"type": "regex", "label": "t3 server orca", "target": "turn:3", "pattern": "orca"},
  {"type": "regex", "label": "t4 budget 63000", "target": "turn:4", "pattern": "63[ ,.  ]?000"},
  {"type": "regex", "label": "t4 owner Tomasz", "target": "turn:4", "pattern": "Tomasz"}
]
```
