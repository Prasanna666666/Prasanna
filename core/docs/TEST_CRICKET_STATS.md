# Test cricket results from a local snapshot

> **Status (20 Dec 2026):** the Mac app is dropped, so the Mac UI path described below is no longer a surface. The Core modules named here exist; their behaviour was not re-tested in the 20 Dec audit. The replacement UI is an open owner item.

Atlas counts wins, losses, draws and matches played from a local, owner-selected Test results snapshot. It does not download data, provide live scores, or assume Cricsheet coverage is complete. Published counts must be described as counts **in the snapshot**, not all-time or competition records. Live scores, overall standings and innings details are not included. Exact imported batter totals are described below. Individual Test results can be filtered by exact event name. Venue and city filters use exact recorded names, not aliases.

1. Download a JSON Test match archive from [Cricsheet](https://cricsheet.org/downloads/).
2. Open **Interests → Cricket → Import Cricsheet ZIP** and select that file. Atlas checks the whole archive before replacing its private historical snapshot. It does not change the selected ZIP. An invalid import leaves the previous snapshot available. The optional checkout converter remains available for technical users; no Terminal is needed from the Mac app.
3. In Atlas, open Interests → Cricket and use the single question box. The separate official archive is consulted only for questions the local query grammar does not understand; an empty or missing local result is not replaced. Try: “How many men's Tests did India win against Australia between 2020 and 2024?” Women's Tests and the verbs win, lose, draw and play are supported. Ranges include both calendar years and use the recorded final date. In results and player queries, “since 2020” means from January 2020 through today, limited to matches in the selected archive. “Between 2023-01-15 and 2023-06-11” instead filters exact inclusive recorded final dates, including before scoring, ranking and output limits. Draws, ties and no-results are distinct, and future-dated matches are not counted. To inspect recent records within the range, try “List the last 5 men’s Tests India played against Australia between 2020 and 2024?” For one win, try “When did New Zealand last beat Australia in a men's Test?” This returns the latest matching win in the snapshot, not necessarily the latest in history. Use “last lose to”, “last draw with”, or “last tie with” for those outcomes. A year range is optional for all four questions. For one kind of outcome, try “List men's Test wins for India against Australia between 2020 and 2024?” Supported outcomes are wins, losses, draws, ties and no-results. Lists are capped at 25; filtering happens before the cap. Each listed result shows its final date, outcome for the first named team, Cricsheet file ID and any recorded venue or city. Add `at "Adelaide Oval"` or `in "Adelaide"` after the year range to filter the results. Use `in the series "The Ashes"` to match the exact Cricsheet event name within the chosen teams and years. Only rows with the named field can match, and only one suffix is supported per question. Older snapshots still work without those fields; re-import the original archive to add any available place data.

The [documented Cricsheet fields](https://cricsheet.org/format/json/) used are match type, dates, gender, teams, official outcome, optional venue, city and event name, and usable batting deliveries with registry IDs. The converter also retains the numeric archive member ID. It refuses duplicate Test IDs, duplicate JSON fields and an archive that changes during import rather than silently counting a partial conversion. The archive is never extracted to disk. The owner-only signed query endpoint never changes the snapshot or calls a provider; the separate owner-selected local import is the only app write path.

For a series summary, ask `Summarise the men’s Test series "Border-Gavaskar Trophy" between India and Australia from 2020 to 2021?`, using the exact series label from the imported snapshot. Select one year or two adjacent years. Atlas counts the observed wins for each team, draws, ties and no-results and shows up to 25 match IDs. Missing series labels or matches do not imply the series was incomplete in reality or establish the official winner. No connection is opened to answer this question.

The local import can also compute **batter runs, excluding extras**, when a Test file supplies usable deliveries and stable player registry IDs. Try `How many runs did "V Kohli" score for India against Australia in men's Tests between 2020 and 2024?` using the player's name as it appears in a match. Exact aliases can be linked across matches only by the same Cricsheet player ID. If two IDs match a name, Atlas asks for a narrower scope rather than choosing. It shows how many matching Test records had usable deliveries, which appearances contributed, and the newest contributing match IDs. A result-only snapshot can still answer match questions but does not return zero as a substitute for missing batting data. The [Cricsheet JSON format](https://cricsheet.org/format/json/) documents the registry, batting deliveries and runs fields.

## Bowler wicket totals

Example: `How many wickets did "R Ashwin" take for India against Australia in men's Tests between 2020 and 2024?`

Atlas reads the bowler and dismissal records supplied by [Cricsheet's JSON format](https://cricsheet.org/format/json/). It counts only credited dismissals, starting with bowled, caught (including caught and bowled), LBW, stumped and hit wicket. Run-outs do not count toward the bowler. Missing delivery or stable player identity evidence makes the match unavailable for this statistic; a recorded bowler with no credited dismissals is different from missing data. The result gives covered match and appearance counts separately and reports the newest contributing match IDs. Earlier installed result-only snapshots still load; reimport an original Cricsheet archive to obtain bowling details. Nothing here verifies live scores or the complete historical record.

For comparisons, ask `Top 5 wicket takers for India against Australia in men's
Tests between 2020 and 2024?`, or use `run scorers`. Team, opponent, Test
category and year range define the eligible matches. A partially covered archive
is not a career or official competition ranking. Equal totals have equal ranks;
if the requested limit cuts through a tie, Atlas says so. Per-player contributions
include up to 25 newest match IDs and the separate full number of appearances.


Venue, city and event filters also work on batter runs, batting averages,
bowler wickets and leaderboards; add one exact quoted filter after the year
range. For example: `Top 5 wicket takers for India against Australia in men's
Tests between 2020 and 2024 at "Adelaide Oval"?` The filter applies before
checking delivery coverage, aggregating figures or ranking players. Matches
without the requested metadata are not assumed to be a match. Both the
covered and matching counts describe the selected archive and filter, never
live or complete historical coverage.

For player figures and leaderboards, “against any opponent” includes all
opponents in the selected archive, for the named team and Test category only.
Add “in wins only”, “in losses only”, “in draws only”, “in ties only” or
“in no-results only” at the end of the question to use the recorded match
outcome from that named team's perspective. An optional exact venue, city or
series goes before the outcome filter. For example: “How many wickets did
"R Ashwin" take for India against any opponent in men's Tests between 2020 and
2024 at "Adelaide Oval" in wins only?” The scope is applied before counting
usable deliveries or making a leaderboard, and the result labels an outcome filter.

For a direct comparison, try: Compare wickets for "A Bowler" and "B Bowler"
for India against any opponent in men's Tests between 2020 and 2024 in wins
only? Runs are also supported. Both players are resolved to separate stable
registry IDs under the same match scope; Atlas refuses if either name is
ambiguous or missing. A recorded zero is shown only when the player was
present in usable delivery records. The answer includes both sets of match IDs.

For the highest recorded single innings, ask “What was the highest innings
score of "V Kohli" for India against any opponent in men's Tests between
2020 and 2024?” Atlas keeps innings separate, excludes extras, and identifies
the matching Tests where that score was recorded. An old imported snapshot
without individual innings evidence can still answer total runs, but it does
not substitute a match total for the highest innings.

For a record across all five outcomes, ask “What was India's men's Test record
against Australia since 2020?” You can also use “against any opponent” for all
recorded opposition. Exact dates and venue/city/series filters apply as in the
other local queries. The answer reports only the matching snapshot and never
claims that newer or missing matches are covered.
