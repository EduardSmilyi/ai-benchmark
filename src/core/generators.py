"""Generated prompt content, chosen with the `generator` front-matter key or plan var.

needle: builds {haystack}, about `context_tokens` tokens of filler text with facts hidden at
`needle_depth` (0..1). Deterministic for a given seed, so runs are comparable.
"""

from __future__ import annotations

import random

from config.task import Task

SUBJECTS = ["The archive committee", "A regional power utility", "The night-shift operator", "An apprentice cartographer",
            "The museum's restoration team", "A small logistics firm", "The city library", "A visiting botanist",
            "The harbour authority", "An independent bakery", "The weather station", "A volunteer fire brigade"]
VERBS = ["reviewed", "catalogued", "postponed", "inspected", "re-scheduled", "documented", "measured", "discussed",
         "replaced", "audited", "translated", "summarised"]
OBJECTS = ["the quarterly maintenance logs", "an old set of survey maps", "the drainage plans for the eastern district",
           "several crates of donated books", "the calibration records of its instruments", "a backlog of delivery notes",
           "the minutes of last winter's meetings", "a damaged stained-glass panel", "the tide tables for next season",
           "the inventory of spare parts", "a proposal for new street lighting", "the recipes of the founding owner"]
TAILS = ["before the end of the month.", "with unusual care.", "despite the poor weather.", "after a long delay.",
         "in the presence of two auditors.", "without any notable findings.", "as part of a routine check.",
         "while waiting for new equipment.", "and filed a short report.", "for the third time this year."]


def needle_haystack(tokens: int, needles: list[str], depth: float, seed: int = 7) -> str:
    rnd = random.Random(seed)
    target_chars = int(tokens * 5.4)  # this filler is ~5.4 characters per token (measured on Qwen-family tokenizers)
    sentences: list[str] = []
    size = 0
    while size < target_chars:
        s = f"{rnd.choice(SUBJECTS)} {rnd.choice(VERBS)} {rnd.choice(OBJECTS)} {rnd.choice(TAILS)}"
        sentences.append(s)
        size += len(s) + 1
    n = len(sentences)
    for i, needle in enumerate(needles):
        d = min(0.98, max(0.02, (depth + i * 0.31) % 1.0))
        sentences.insert(int(n * d), needle)
    paras = [" ".join(sentences[i:i + 8]) for i in range(0, len(sentences), 8)]
    return "\n\n".join(paras)


def prepare(task: Task) -> None:
    gen = task.vars.get("generator")
    if gen == "needle":
        needles = task.vars.get("needles") or ["The secret project code name is AMBER-FALCON-7731."]
        if isinstance(needles, str):
            needles = [needles]
        task.vars["haystack"] = needle_haystack(int(task.vars.get("context_tokens", 32000)), needles,
                                              float(task.vars.get("needle_depth", 0.5)), int(task.vars.get("seed", 7)))
    elif gen:
        raise ValueError(f"unknown generator {gen!r}")
