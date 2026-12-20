---
id: it-question
title: Scripted IT question
timeout_min: 15
tags: [quick, knowledge]
---
## Prompt
Answer this IT question and save the answer as Markdown in a file named `answer.md` in the current directory (also reply with a one-sentence summary):

"Compare how TCP+TLS 1.3 and QUIC (HTTP/3) establish a secure connection. How many round trips does each need before the first byte of application data on a fresh connection and on a resumed connection (0-RTT)? Explain head-of-line blocking and why QUIC avoids it at the transport layer but not completely end-to-end. Finish with a short table comparing both on handshake RTTs, head-of-line blocking, connection migration and middlebox compatibility."

## Rubric
Correct facts: TCP 1 RTT + TLS 1.3 1 RTT = 2 RTT fresh (1-RTT with TFO+0-RTT edge cases), TLS 1.3 resumption allows 0-RTT data; QUIC 1 RTT fresh, 0-RTT resumed; HOL blocking explanation (TCP byte stream vs independent QUIC streams; still possible within one stream / QPACK / app layer); connection IDs enable migration; UDP blocked/throttled by some middleboxes. Clear structure and a correct table. answer.md must exist.

## Checks
```json
[
  {"type": "file_exists", "label": "answer.md written", "glob": "answer.md"},
  {"type": "regex", "label": "mentions 0-RTT", "target": "file:answer.md", "pattern": "0-?RTT"},
  {"type": "regex", "label": "mentions head-of-line", "target": "file:answer.md", "pattern": "head[- ]of[- ]line"},
  {"type": "regex", "label": "mentions connection migration / IDs", "target": "file:answer.md", "pattern": "migration|connection ID"},
  {"type": "regex", "label": "has a markdown table", "target": "file:answer.md", "pattern": "\\|\\s*-{3,}", "flags": ""}
]
```
