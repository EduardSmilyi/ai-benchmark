---
id: vision
title: Image understanding (counting shapes)
timeout_min: 10
tags: [vision]
---
## Image
assets/shapes.png

## Prompt
Look at the image. Reply with a JSON object only, with keys "red_squares", "blue_circles", "green_triangles" (integers), "background_color" (one word) and "top_left_shape" (what shape and color is closest to the top-left corner).

## Expected
{"red_squares": 3, "blue_circles": 2, "green_triangles": 1, "background_color": "yellow", "top_left_shape": "red square"}

## Rubric
2 points per correct field. Background may be called yellow or light yellow / cream.

## Checks
```json
[
  {"type": "json", "label": "counts", "equals": {"red_squares": 3, "blue_circles": 2, "green_triangles": 1}},
  {"type": "regex", "label": "background yellow", "pattern": "\"background_color\"\\s*:\\s*\"[^\"]*(yellow|cream|beige)"},
  {"type": "regex", "label": "top-left red square", "pattern": "\"top_left_shape\"\\s*:\\s*\"[^\"]*red[^\"]*square"}
]
```
