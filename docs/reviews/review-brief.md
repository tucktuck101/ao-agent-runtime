# Adversarial review brief

The standing instructions for each adversarial review round. Each round uses fresh Codex and Fable reviewers working independently and read-only.

## Mandate

1. **Find faults:** contradictions, unjustified assumptions, missing failure modes, security holes, capacity and cost errors, operability gaps. Every finding cites the document and section it attacks and gives a concrete failure scenario.
2. **Find simplifications** (from round 3 onwards): components, mechanisms, specs, configuration, states or features that could be removed, merged or deferred without failing a stated requirement or the Software Factory use case. For each simplification, name what is removed, the requirement or decision it still satisfies, the risk it adds, and what it would cost to add back later. Over-engineering is a finding even when the design is correct.
3. **Judge on merit:** a decision being the maintainer's preference is not a defence. Check external facts against primary sources.

## Severity

- **Critical:** the design will fail or be unsafe.
- **Major:** significant rework or risk.
- **Minor:** a small fault or a wording problem.
- **Simplify-High, Simplify-Medium, Simplify-Low:** how much complexity a simplification removes, relative to the risk it adds.

## Output

1. Verdict.
2. Findings table: ID, Severity, Area, Claim attacked (doc reference), Failure scenario, Suggested fix.
3. Simplifications table: ID, Rating, What to remove or merge, Requirement still met, Risk added, Cost to add back.
4. Detailed Critical and Major findings, and Simplify-High items.
5. Internal contradictions.
6. What could not be verified.

## Handling

- **Technical faults and simplifications that change no visible behaviour:** fixed by subagents, each owning separate files.
- **Faults and simplifications that change what a user, developer or operator sees:** escalated to the maintainer one at a time, with a recommendation.
- Rounds continue until a round finds no Critical or Major faults and no Simplify-High items.
