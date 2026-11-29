# lx-2 registration: does the REASON behind a moved line predict the result? (frozen 2026-11-29, before any lu-1 row is saved)

**Feature.** lu-1 (`line_usual.py`, VERSION "lu-1") computes, at grade time, the player's usual line:
- the mean of the last 10 prior closing lines, with at least 3 events;
- same player, stat, period and platform, standard lines only;
- the current event excluded.

It marks the line "above" or "below" when the gap is at least 1.0 and at least 10% of the usual line. It then lists the registered reason codes (`line_usual.CODES`) whose dated pre-game fact points the same way. Every row is appended to a side store (one per service), with the grade-time values.

**Nothing here moves a grade until this test passes.**

## Data
- **Window:** forward only, from the first lu-1 side-store row. There is no backfill and no snapshot reuse; W48 has been read.
- **Unit:** the last pre-start side-store row per (sport, platform, event, player, stat, period, line). It is joined to the settled outcome of the same line from that sport's record/settlement.
- **Populations:** seen board lines only.

## Hypotheses (fixed now)
- **H1:** on lines moved **above** usual **with** at least one reason, the model's side hits at least the sport's overall rate. On lines moved above usual **without** a reason, the model's Under is what loses or wins: measured separately.
- **Candidate R1 (side rule):**
  - **Unexplained moves:** on an "above" line with no reason, take Under. On a "below" line with no reason, take Over. This is the "the book moved without public cause, fade it" idea.
  - **Explained moves:** keep the model's side.
- **Candidate R2:** the same rule restricted to `slate_repriced` lines, treated as unexplained.

## Metric and gates
- **Metric:** paired hit rate against the live side over all scored seen lines of the sport, with a match-clustered bootstrap (2,000 replicates, seed 1129) and Holm correction across R1, R2 and sports.
- **Pass** requires all of the following:
  - Δ ≥ +0.3 pts.
  - Holm p < 0.05.
  - Flipped-unit hit rate ≥ 52%.
  - Neither side's hit rate down by more than 2 pts.
  - The graded count unchanged.
  - The rule active on at least 2 of 3 forward ISO weeks.
- **Reported alongside:**
  - hit rate by (direction × explained × model side);
  - each reason code's count and hit rate (descriptive);
  - the unexplained rate per sport.
- **Review:** at 4 ISO weeks after the first row, and only once the sport has at least 300 moved, scored lines.
- **A pass** means a forward shadow and then an owner preview (Nov 5 rollback), never a direct switch.
