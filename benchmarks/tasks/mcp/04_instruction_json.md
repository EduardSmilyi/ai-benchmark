---
id: instruction-json
title: Strict instruction following (structured extraction)
timeout_min: 10
tags: [instructions]
---
## System
You are a data extraction service. You output raw JSON only: no markdown, no code fences, no comments, no explanation.

## Prompt
Extract the invoice below into a JSON object with exactly these keys:
- "invoice_number" (string)
- "issue_date" (string, ISO format YYYY-MM-DD)
- "seller" (string, company name only)
- "buyer_vat" (string, VAT ID of the buyer)
- "currency" (string, ISO 4217 code)
- "items" (array of objects with "name" (string), "qty" (number), "unit_price" (number))
- "total_net" (number)
- "total_gross" (number, net + 23 % VAT, rounded to 2 decimals)

INVOICE
Nr: FV/2026/11/0457 — wystawiona 3 listopada 2026 r.
Sprzedawca: Nordlicht Software Sp. z o.o., ul. Długa 5, 31-147 Kraków, NIP PL6762468791
Nabywca: Orbit Robotics GmbH, Berlin, USt-IdNr. DE312456789
Pozycje:
  * Licencja "Atlas Pro" (roczna) — 3 szt. × 1 200,00 EUR
  * Wdrożenie i szkolenie — 1 usł. × 2 450,50 EUR
  * Wsparcie premium (godziny) — 12 h × 85,00 EUR
Razem netto: 7 070,50 EUR

## Expected
{"invoice_number":"FV/2026/11/0457","issue_date":"2026-11-03","seller":"Nordlicht Software Sp. z o.o.","buyer_vat":"DE312456789","currency":"EUR","items":[{"name":"Licencja \"Atlas Pro\" (roczna)","qty":3,"unit_price":1200.0},{"name":"Wdrożenie i szkolenie","qty":1,"unit_price":2450.5},{"name":"Wsparcie premium (godziny)","qty":12,"unit_price":85.0}],"total_net":7070.5,"total_gross":8696.72}

## Rubric
Exactness matters: output must be raw JSON only (no fences or prose), exactly the requested keys, correct types and values. total_gross = 8696.72. Deduct heavily for extra text or wrong numbers.

## Checks
```json
[
  {"type": "not_regex", "label": "no code fences", "pattern": "```"},
  {"type": "regex", "label": "starts with {", "pattern": "^\\s*\\{", "flags": ""},
  {"type": "json", "label": "exact keys and types", "exact_keys": true,
   "required": {"invoice_number": "str", "issue_date": "str", "seller": "str", "buyer_vat": "str", "currency": "str", "items": "list", "total_net": "number", "total_gross": "number"}},
  {"type": "json", "label": "values", "equals": {"invoice_number": "FV/2026/11/0457", "issue_date": "2026-11-03", "buyer_vat": "DE312456789", "currency": "EUR", "total_net": 7070.5, "total_gross": 8696.72}}
]
```
