-- 0033: which version of the split's rules made each proposal.
--
-- allocation_proposals_raw gains rules_version: `derive/split.py`'s RULES_VERSION when the proposal was written (an
-- integer, raised whenever a change to the rules would split the same cash differently). A proposal written before
-- this migration has it NULL, which counts as older than every version. An OPEN proposal whose rules_version is older
-- than the current rules is made again on the next run, for the same cash, exactly as more cash replaces one: the old
-- one becomes 'replaced' and keeps its lines (a proposal is a record and is never deleted). The view is unchanged.

ALTER TABLE allocation_proposals_raw ADD COLUMN rules_version INTEGER;
