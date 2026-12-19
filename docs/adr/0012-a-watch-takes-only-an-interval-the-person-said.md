# `create_watch` accepts only an interval the person said, found in their own words

Spec story 39 says the Agent asks how often to check rather than guessing. A tool schema that requires `interval_seconds` only proves the model supplied a number: `qwen/qwen3-coder-next` invented 60, while the tool description and system prompt both said to ask. So the check is in the Tool, not the model: `create_watch` runs only if its `interval_seconds` equals an interval the person gave in the request being answered, read by `stated_intervals` (`harness/intervals.py`). Otherwise it creates nothing and tells the model to ask (nothing stated) or which interval the person actually said (a different number). The person answers in the Thread; their next message starts the next Run, which passes.

- **The person's words are their Thread messages up to the one being answered, back to the last Watch created in the Thread.** An answer to a clarifying question ("which folder?") belongs to the request that gave the interval; an interval given for one Watch is not reused for the next. A Run's own Thread (its first message is the Task's prompt) has no person's interval unless the prompt contains one.
- **It reads English frequencies, not any duration**: "every 5 minutes", "each 30s", "hourly", "every half hour", "once a day", "an interval of 2 hours", and a short reply that is only a duration ("10 minutes", "ok, 10m"). "In the last 5 minutes" and "in 5 minutes" are not intervals. The supported forms and what is left out are in the module docstring.
- **A reply like "yes" to a suggested interval is not one.** The Agent asks again and the person restates it. Reading agreement would need the model's own wording, which is the guess this removes.
- **The model's number must match.** It does not fill the interval in for a model that left it out or got it wrong: it names the person's interval in the error and the model calls again. A person who writes "my daily notes" can make `daily` a candidate, but only a model that then passes exactly 86400 is accepted.
- **Not touched:** `/watch` and `POST /tasks` are the person's own explicit interval and bypass the check.

## Considered Options

- **A Watch created without an interval from the person starts paused and posts an Approval or question to confirm it.** Rejected: it needs a new Task state and a new Approval kind with their own storage, client and TUI handling, to get what a refused call plus one chat question already gives; and a paused Watch the model made up is still a guess in the list of Tasks.
- **Trust the prompt and tool description (what #25 did).** Rejected: a model ignored them.
- **Let a language model judge whether the person gave an interval.** Rejected: it brings back the model dependence being removed, and the check would not be deterministic in tests.
