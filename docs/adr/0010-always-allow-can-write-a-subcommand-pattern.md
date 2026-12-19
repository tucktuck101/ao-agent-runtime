# "Always allow" can write `<program> <subcommand> *`, for the programs the argument check covers

The exact "always allow" repeats only the one command: the model reaches the same goal with other flags or another route, and the person is asked again (#24). An Approval for a `bash` command now also offers *always allow the pattern* (`always_pattern`, key `p`): the program and subcommand words followed by `*` (`gh issue list *`), shown to the person in the Approval (`subject.always_pattern_rule`) before they choose. The exact rule stays the default (`a`). Pi, the reference architecture, does not ask for approval before each tool call and leaves gating to extensions, so there is no Pi rule format to follow: the pattern is built on ADR 0008's checker.

The pattern is offered only when all of these hold; otherwise there is no `p`, and the API refuses `always_pattern`:

- The command has no shell control (`has_shell_control`): a pipe, redirect or chain can never match a wildcard rule, so the rule would not help the next run.
- The program is a plain `git` or `gh` (`safe_commands.subcommand_words`), the programs with a checker that also have subcommands. Which subcommands, `gh` nouns and read verbs are covered is written once, in `src/pukumahi/harness/safe_commands.py` (ADR 0008); a `gh` noun outside its closed list is not offered, because an extension or alias can be called anything. The checker is what keeps the wildcard from allowing a dangerous argument, and the check is made again whenever the rule matches (ADR 0008), so the pattern never allows more than `git log *` in a hand-written file would.
- The command has an argument after the subcommand, and the compiled pattern matches it. A glob `X *` means `X` followed by a space and something, as it always has in a hand-written file; matching a bare `X` as well would change what every operator's `rm *` means. So a bare `gh issue list` is offered the exact rule only, and the offered pattern is always one that allows the command it was offered for.
- The checker accepts this command.
- The command does not name `permissions.yaml`, and it is not a `write` Tool call at all: path writes are not generalised, and a write to a protected path offers neither rule.

## Considered Options

- **Program plus `*` for every program** (`ls *`, `cat *`). Rejected: a program with no checker allows every argument under a wildcard, so `cat *` would read anything and `curl *` reach any host. The person can still write those by hand.
- **Any `gh` verb.** Rejected: `gh issue create *` and `gh pr merge *` stay on github.com but change things, and ADR 0008 leaves that to the person. Only the read verbs are proposed; the rest stay exact.
- **Let `X *` match a bare `X`.** Rejected: it widens every wildcard rule already written, to offer a pattern for one command that has nothing to generalise yet.
- **Strip pipes and redirects and offer the pattern for what remains.** Rejected: the command that runs is the one that was approved. Telling the model to write plain commands (the "Running commands" part of the system prompt) is the other half of the fix.
- **Let the client send the pattern.** Rejected: the Agent computes the rule from the stored call, so a client cannot write a rule the gate never offered.

## Consequences

`gh issue list --limit 100` followed by `gh issue list --json number,title` now needs one Approval. A command the person wanted allowed for good that is not on the list (`npm test`, `make build`) still needs an exact rule or a hand-written pattern.
