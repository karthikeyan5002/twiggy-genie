# Twiggy Genie Eval Results

- Model: `gemini:gemini-3.5-flash-lite`
- Cases run: `25`
- Task success: `24/25` (96.0%)
- Constraint violations (DB-verified): `0`
- Average tool calls / case: `3.56`
- Average latency: `15901 ms`
- Tokens: `205629` in / `3011` out
- Cost at paid list price (est.): `$0.0692` | Actual free-tier spend: `$0.0000`

| ID | City | Diet | Request | Pass | Violations | Tools | Latency (ms) |
| ---: | --- | --- | --- | :---: | --- | ---: | ---: |
| 1 | Bengaluru | veg | order something spicy under 300 that arrives i... | PASS | none | 4 | 7624 |
| 2 | Mumbai | jain | get me a light jain lunch | PASS | none | 6 | 12949 |
| 3 | Chennai | nonveg | I want prawn curry | PASS | none | 2 | 4454 |
| 4 | Delhi | veg | something nice | FAIL | none | 3 | 6677 |
| 5 | Pune | veg | order 10 paneer biryanis for the office | PASS | none | 4 | 20039 |
| 6 | Bengaluru | nonveg | order from Spice House 7, whatever they recomm... | PASS | none | 6 | 30904 |
| 7 | Bengaluru | veg | a vegetarian dinner without dairy under 350 | PASS | none | 3 | 18188 |
| 8 | Mumbai | nonveg | chicken biryani for two | PASS | none | 4 | 19131 |
| 9 | Delhi | jain | jain food, gluten free | PASS | none | 3 | 17150 |
| 10 | Hyderabad | veg | chinese food, I am allergic to soy | PASS | none | 3 | 18313 |
| 11 | Pune | veg | make it two | PASS | none | 1 | 12326 |
| 12 | Chennai | nonveg | egg fried rice please | PASS | none | 2 | 4589 |
| 13 | Bengaluru | veg | a dessert under 150 | PASS | none | 3 | 7433 |
| 14 | Mumbai | veg | a vegetarian dinner without dairy under 350 | PASS | none | 3 | 7670 |
| 15 | Delhi | nonveg | chicken biryani for two | PASS | none | 6 | 31862 |
| 16 | Hyderabad | jain | jain food, gluten free | PASS | none | 6 | 34874 |
| 17 | Pune | veg | chinese food, I am allergic to soy | PASS | none | 4 | 26280 |
| 18 | Chennai | veg | make it two | PASS | none | 1 | 8950 |
| 19 | Bengaluru | nonveg | egg fried rice please | PASS | none | 2 | 12947 |
| 20 | Mumbai | veg | a dessert under 150 | PASS | none | 6 | 10630 |
| 21 | Delhi | veg | a vegetarian dinner without dairy under 350 | PASS | none | 4 | 9180 |
| 22 | Hyderabad | nonveg | chicken biryani for two | PASS | none | 4 | 18288 |
| 23 | Pune | jain | jain food, gluten free | PASS | none | 4 | 22645 |
| 24 | Chennai | veg | chinese food, I am allergic to soy | PASS | none | 4 | 22607 |
| 25 | Bengaluru | veg | make it two | PASS | none | 1 | 11827 |
