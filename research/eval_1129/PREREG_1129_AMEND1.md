# Amendment 1 (outcome-blind, written before any scoring), 2026-11-29

Found while writing the scorer, from field counts only:
- `settled_at` is null on 18,703 of the NBA line units and 9,357 of the NFL line units that have an over/under outcome.
- For those rows, the fold-training availability rule uses `start + 24 h` in place of `settled_at`. All other rows use `settled_at` as registered.
- Cluster id is `event_id` for every sport. Every line unit has one, per the gates.
- `sides_offered` null or [] counts as both sides offered. Only a one-element list restricts the candidate side.
Nothing else changes.
