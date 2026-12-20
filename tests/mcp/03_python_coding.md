---
id: python-coding
title: Python coding with hidden unit tests
timeout_min: 15
tags: [quick, code]
---
## Prompt
Write Python 3 code (standard library only) that implements these three functions. Put all of the code in ONE ```python code block. No example usage, no input().

1. `parse_duration(text: str) -> int` — converts strings such as "1h30m", "45s", "2d4h", "1d 2h 3m 4s", "90m" into a number of seconds. Units: d, h, m, s; any order is NOT allowed (must be d,h,m,s order, each at most once); spaces between parts are allowed; case-insensitive. Raise `ValueError` for empty, malformed or out-of-order input.
2. `top_k_frequent(words: list[str], k: int) -> list[str]` — the k most frequent words, sorted by frequency (descending), ties broken alphabetically (ascending). Words are compared case-insensitively and returned in lower case.
3. `merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]` — merges overlapping or touching closed intervals (e.g. (1,3) and (3,5) merge) and returns them sorted. Input may be unsorted; intervals where start > end must raise `ValueError`.

## Rubric
Correctness against edge cases (most weight), clean readable code, type hints, sensible errors. The automatic tests are the main signal.

## Checks
```json
[
  {"type": "python_tests", "label": "hidden unit tests", "code": "import itertools\nassert parse_duration('1h30m') == 5400\nassert parse_duration('45s') == 45\nassert parse_duration('2d4h') == 2*86400 + 4*3600\nassert parse_duration('1d 2h 3m 4s') == 86400 + 7200 + 180 + 4\nassert parse_duration('90M') == 5400\nfor bad in ['', '5', 'h', '1x', '3m2h', '1h1h', '1.5h']:\n    try:\n        parse_duration(bad)\n    except ValueError:\n        pass\n    else:\n        raise AssertionError('no ValueError for ' + repr(bad))\nassert top_k_frequent(['b','a','B','c','a','b'], 2) == ['b', 'a']\nassert top_k_frequent(['x','y','z'], 2) == ['x', 'y']\nassert top_k_frequent(['Apple','apple','pear'], 1) == ['apple']\nassert merge_intervals([(5,7),(1,3),(2,4)]) == [(1,4),(5,7)]\nassert merge_intervals([(1,3),(3,5)]) == [(1,5)]\nassert merge_intervals([]) == []\nassert [tuple(x) for x in merge_intervals([(1,10),(2,3),(11,12)])] == [(1,10),(11,12)]\ntry:\n    merge_intervals([(3,1)])\nexcept ValueError:\n    pass\nelse:\n    raise AssertionError('no ValueError for (3,1)')"}
]
```
