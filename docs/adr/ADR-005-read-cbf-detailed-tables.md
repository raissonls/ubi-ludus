# ADR-005: Read CBF's detailed tables

- **Status:** Accepted
- **Date:** 2026-12-20
- **Related:** [ADR-001](ADR-001-architecture.md) (adds a provider), [ADR-003](ADR-003-drop-api-football.md), [PRD](../PRD.md) FR-10, FR-12, FR-15, risk R4

## Context

The free data provider does not serve the Copa do Brasil, and no provider says who broadcasts a match: the rights table only lists who may. CBF publishes, for each edition of its competitions, a detailed table with the matches, the times and the broadcasters of each one. Its pages read that table as a JSON file.

The PRD ruled scraping out for Phase 1 (risk R4). The owner decided to read CBF's tables, automatically.

## Decision

- A `cbf` provider reads the detailed table, two calls per competition and edition, identifying the project in the `User-Agent`.
- It serves the Copa do Brasil (matches and broadcasters) and the Série A (broadcasters; football-data.org's copy of the match is still the one published).
- The broadcasters CBF names replace the rights table for that match, as `confirmed` with source `provider`. An override still wins. A match CBF names nobody for keeps the rule.
- Clubs of a competition only CBF serves that are not in `data/teams.yml` are added by themselves, with a neutral shirt.
- The provider is **optional**: when it fails, the daily publish goes on without what it gives.

## Risks accepted

- **Terms.** CBF's [terms](https://www.cbf.com.br/termos-de-uso) forbid copying its content without authorisation, commercial or not. We take facts only (who, when, where to watch), never crests or text, and stop if CBF asks. This is not legal advice.
- **No documented API.** The pages or the JSON can change, or CBF can refuse GitHub's shared addresses, on any day. The run stays green with a warning; the Copa do Brasil disappears from the site until it is fixed.

## Not covered by this decision

Reading any other website. Each one needs its own decision, after reading its terms.
