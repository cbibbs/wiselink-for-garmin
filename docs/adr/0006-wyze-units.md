# ADR-0006: Wyze mass units are configuration, verified per user

Status: Accepted (2026-12-12), to be confirmed with real data

## Context
The Wyze API record does not state its unit. Prior art (svanhoutte/
wyze_garmin_sync) treats `weight` as pounds but passes muscle and bone mass to
Garmin unconverted, which is inconsistent. The unit may follow the scale's
display setting.

## Decision
- `WYZE_MASS_UNIT` (`lb` default, or `kg`) applies to every mass field
  (`weight`, `muscle`, `bone_mineral`).
- `wiselink inspect` (local only) prints the latest records with the app's
  displayed values for comparison, so the user can confirm the unit.
- Plausibility checks (SPEC 4.2) reject a weight outside 20 to 350 kg after
  conversion, which catches a wrong unit setting loudly before bad data lands
  in Garmin.

## Follow-up
Confirm with the maintainer's Scale Ultra data at the first end-to-end run and
update this ADR.
