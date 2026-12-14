# At-least-once Runs with a side-effect journal

A Run interrupted by a crash or deploy is resumed, not restarted or failed. Its context is rebuilt from the append-only Session log, the Work item goes back to the front of the queue, and the agent sees a "recovered after interruption" marker. Work items are delivered at least once: Trigger dedup keys stop duplicate Work items, and after N crashes the Work item is marked failed and raises a Human request, so it cannot crash-loop the agent.

Because resuming can repeat a tool call, tools with side effects are journalled in the durable store: a record is written before the call and another with its result afterwards, and each call carries a stable idempotency key. On recovery, a call that started but never completed is marked unknown and is never re-run automatically. The model is told to check before retrying, or the policy raises a Human request.

## Considered Options

- **Restart the Work item in a fresh Session.** Rejected because it wastes spend and repeats reasoning, and still needs the journal.
- **Fail the Work item and notify someone.** Rejected because every routine deploy or crash would need a human.
- **Retry interrupted calls automatically.** Rejected because few real tools are idempotent, and a duplicate email or payment cannot be undone.
