---
id: math-reasoning
title: Multi-step math and logic reasoning
timeout_min: 15
tags: [reasoning]
---
## Prompt
Solve the following problems. Think step by step, then finish your reply with a JSON object in a ```json code block with keys "a1" … "a6" holding only the final answers (numbers as numbers, time as "HH:MM").

1. A train leaves at 14:35 and travels 312 km at a constant 78 km/h. At what time does it arrive?
2. What is the sum of all integers from 1 to 1000 (inclusive) that are divisible by 3 or by 5?
3. A fair coin is flipped 4 times. What is the probability of getting exactly two heads? (decimal)
4. A shop raises a price by 20 %, then lowers the new price by 25 %. What is the net change in percent? (negative for a decrease)
5. How many trailing zeros does 100! (100 factorial) have?
6. What is the smallest positive integer n such that n mod 4 = 3, n mod 5 = 4 and n mod 7 = 6?

## Expected
a1 "18:35" · a2 234168 · a3 0.375 · a4 -10 · a5 24 · a6 139

## Rubric
Each correct final answer is worth 1.5 points (9); 1 point for clear, correct reasoning. Wrong answers with good reasoning get no answer points.

## Checks
```json
[
  {"type": "json", "label": "a1 arrival", "equals": {"a1": "18:35"}},
  {"type": "json", "label": "a2 sum", "equals": {"a2": 234168}},
  {"type": "json", "label": "a3 probability", "equals": {"a3": 0.375}},
  {"type": "json", "label": "a4 net change", "equals": {"a4": -10}},
  {"type": "json", "label": "a5 trailing zeros", "equals": {"a5": 24}},
  {"type": "json", "label": "a6 CRT", "equals": {"a6": 139}}
]
```
