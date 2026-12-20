-- 0030: each symbol's own volatility, as a read-only view over the scores the engine step builds.
--
-- valuation_scores carries one 'volatility_2y' row per symbol (derive/shape.py): the sample standard deviation of the
-- daily log returns of the adjusted closes dated within 730 calendar days of the symbol's newest final close, times
-- the square root of 252, as a fraction (0.28 = 28%). A symbol without a close 700 days back has no value and says why
-- in status_reason. Holds apply through valuation_scores like any score.
--
-- factor is D2's scoring of that number: 3 when value <= 0.25, 2 when value <= 0.35, 1 above, NULL when there is no
-- value. Changing a threshold is a new migration, not an edit of this one. Data only: nothing here says what to do.

CREATE VIEW own_volatility AS
SELECT symbol, date, value,
       CASE WHEN value IS NULL THEN NULL
            WHEN value <= 0.25 THEN 3
            WHEN value <= 0.35 THEN 2
            ELSE 1 END AS factor,
       status, status_reason, hold_ids
FROM valuation_scores
WHERE metric = 'volatility_2y';
