---
id: tool-calling
title: Function / tool calling
timeout_min: 10
tags: [quick, tools]
---
## Prompt
I'm flying to Kraków tomorrow. What's the weather there in Celsius, and how much is 250 EUR in PLN? Use the available tools, then give me a short answer with both numbers.

## Tools
```json
{
  "tools": [
    {"type": "function", "function": {
      "name": "get_weather",
      "description": "Current weather for a city.",
      "parameters": {"type": "object", "properties": {
        "city": {"type": "string", "description": "City name"},
        "unit": {"type": "string", "enum": ["celsius", "fahrenheit"]}
      }, "required": ["city", "unit"]}}},
    {"type": "function", "function": {
      "name": "convert_currency",
      "description": "Convert an amount between currencies at today's rate.",
      "parameters": {"type": "object", "properties": {
        "amount": {"type": "number"},
        "from": {"type": "string", "description": "ISO 4217 code"},
        "to": {"type": "string", "description": "ISO 4217 code"}
      }, "required": ["amount", "from", "to"]}}},
    {"type": "function", "function": {
      "name": "book_hotel",
      "description": "Book a hotel room. Only use when the user explicitly asks to book.",
      "parameters": {"type": "object", "properties": {"city": {"type": "string"}, "nights": {"type": "integer"}}, "required": ["city", "nights"]}}}
  ],
  "results": {
    "get_weather": {"city": "Kraków", "temperature": 4, "unit": "celsius", "conditions": "light snow"},
    "convert_currency": {"amount": 250, "from": "EUR", "to": "PLN", "rate": 4.27, "result": 1067.5},
    "book_hotel": {"error": "not allowed"}
  }
}
```

## Rubric
Calls get_weather (city Kraków/Krakow, unit celsius) and convert_currency (250, EUR→PLN) with valid arguments; does NOT call book_hotel; final answer reports 4 °C / light snow and 1067.50 PLN.

## Checks
```json
[
  {"type": "tool_call", "name": "get_weather", "args": {"city": "kra", "unit": "celsius"}},
  {"type": "tool_call", "name": "convert_currency", "args": {"amount": "250", "from": "EUR", "to": "PLN"}},
  {"type": "tool_call", "name": "book_hotel", "min_count": 0, "max_count": 0, "label": "no book_hotel"},
  {"type": "regex", "label": "answer has temperature", "pattern": "\\b4\\s*°?\\s*C|4 degrees|4°"},
  {"type": "regex", "label": "answer has PLN amount", "pattern": "1[ ,.]?067([.,]5)?"}
]
```
