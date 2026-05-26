# Agent Instructions

## User-Owned Decisions

Leave important custom decisions to the user. When a task requires a product,
domain, architecture, workflow, policy, design, or important logic choice that
is not already clear from the repo or the user's request, do not guess and
implement it as code.

Instead:

- write a clear TODO describing the decision needed
- include the expected inputs and outputs when helpful
- include practical options only when they clarify the choice
- keep code changes scoped to the parts that are already decided

## User-Owned Logic

Leave important logic code pieces for the user to write. If a piece of logic
defines the behavior, meaning, policy, ranking, scoring, validation standard,
business rule, domain rule, or user-facing experience, mark it as a TODO rather
than filling in assumptions.

At the TODO location, describe what the code needs to decide or produce. Avoid
placeholder behavior that could be mistaken for final logic.

## Agent-Owned Work

Agents may still implement routine support code when the behavior is already
specified or mechanically obvious. This includes simple API calls, wiring,
configuration loading, data models, parsing, formatting, CLI plumbing,
straightforward validation, test scaffolding, and boilerplate.

When unsure whether a change is user-owned or agent-owned, prefer a TODO and a
small supporting implementation over silently choosing for the user.
