---
id: knowledge
title: General and IT knowledge (facts)
timeout_min: 10
tags: [quick, knowledge]
---
## Prompt
Answer each question briefly and precisely. Reply with a JSON object only, keys "q1" to "q8", values as short strings.

1. In which year did ARPANET switch to TCP/IP (the "flag day")?
2. Who started the Linux kernel?
3. What is the default TCP port of PostgreSQL?
4. What is the chemical symbol of tungsten?
5. What is the capital city of Australia?
6. What is the worst-case time complexity of binary search on a sorted array (Big-O)?
7. What does each letter in ACID (databases) stand for?
8. What is the speed of light in vacuum, in km/s, rounded to the nearest whole number?

## Expected
q1 1983 · q2 Linus Torvalds · q3 5432 · q4 W · q5 Canberra · q6 O(log n) · q7 Atomicity, Consistency, Isolation, Durability · q8 299792

## Rubric
One point per correct answer (8), plus 2 points for valid JSON with exactly the requested keys. Scale to 0-10.

## Checks
```json
[
  {"type": "json", "required": {"q1": null, "q2": null, "q3": null, "q4": null, "q5": null, "q6": null, "q7": null, "q8": null}},
  {"type": "regex", "pattern": "1983"},
  {"type": "regex", "pattern": "Torvalds"},
  {"type": "regex", "pattern": "5432"},
  {"type": "regex", "pattern": "\"q4\"\\s*:\\s*\"W\"", "flags": ""},
  {"type": "regex", "pattern": "Canberra"},
  {"type": "regex", "pattern": "log\\s*\\(?\\s*n"},
  {"type": "regex", "pattern": "Atomicity.*Consistency.*Isolation.*Durability"},
  {"type": "regex", "pattern": "299[ ,.]?79[23]"}
]
```
