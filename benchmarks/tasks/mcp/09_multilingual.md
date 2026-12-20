---
id: multilingual
title: Multilingual (English, Ukrainian, Polish)
timeout_min: 10
tags: [language]
---
## Prompt
Do three things and label them "1.", "2." and "3.":

1. Translate into Ukrainian: "Our release was delayed by two days because the integration tests failed on the new build server. We will publish the update on Friday morning."
2. Translate the same two sentences into Polish.
3. Answer this question in Ukrainian, in two or three sentences: «Чим відрізняється процес від потоку в операційній системі?»

## Rubric
Natural, grammatical translations that keep the meaning (two days, integration tests, new build server, Friday morning). Answer 3 is technically correct (separate address space vs shared memory within a process, scheduling, cost of creation/switching) and written in Ukrainian. Deduct for Russian words instead of Ukrainian or mixed languages.

## Checks
```json
[
  {"type": "regex", "label": "Ukrainian letters present", "pattern": "[їєґі]"},
  {"type": "regex", "label": "Polish letters present", "pattern": "[ąęłńśźżó]"},
  {"type": "regex", "label": "Polish 'piątek' (Friday)", "pattern": "piątek|piątku"},
  {"type": "regex", "label": "Ukrainian 'п'ятниц' (Friday)", "pattern": "п['’ʼ]?ятниц"},
  {"type": "regex", "label": "answer mentions потік/процес", "pattern": "пот[іо]к.*процес|процес.*пот[іо]к"}
]
```
