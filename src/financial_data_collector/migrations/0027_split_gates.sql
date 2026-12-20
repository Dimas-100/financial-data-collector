-- 0027: what D3 (opportunity system spec 2026-11-15) says about each targets-file entry, published beside its gap.
--
-- allocation_targets_raw gains maximum (the entry's band top as the file states it: percent, or a plain ratio for
-- direct_passive_ratio, like target; an entry with no `max` shows its own default), gate (why a gated entry gets no
-- new money this run: 'not_audited' | 'low_conviction' | 'review_overdue'; NULL for an ungated entry and for a gated
-- one in good standing) and reported_after_review (the newest earnings report date after the entry's `reviewed` date
-- and on or before the run's day; NULL for an ungated entry or none). The table stays DERIVED, rebuilt from scratch by
-- the engine step under the split's gate. The view gains the same columns after the ones it had (a view's columns are
-- only ever added to); Claude OS reads it.
--
-- allocation_proposals.notes and allocation_lines.reasons carry the new codes (not_audited, low_conviction,
-- review_overdue, over_max, premium, weekly_cap, build, at_target): they are text, so there is no schema change.

ALTER TABLE allocation_targets_raw ADD COLUMN maximum REAL;
ALTER TABLE allocation_targets_raw ADD COLUMN gate TEXT CHECK (gate IN ('not_audited', 'low_conviction', 'review_overdue'));
ALTER TABLE allocation_targets_raw ADD COLUMN reported_after_review TEXT;

DROP VIEW allocation_targets;
CREATE VIEW allocation_targets AS
SELECT account_key, account_type, symbol, rule, kind, target, held_value, gap, side, top, date, sources, note,
       maximum, gate, reported_after_review
FROM allocation_targets_raw;
