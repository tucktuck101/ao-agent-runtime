# At-least-once Runs with a side-effect journal

A Run interrupted by a crash or deploy is resumed, not restarted or failed. Its context is rebuilt from the append-only Session log and the agent sees a "recovered after interruption" marker. Work items are delivered at least once: the Correlation ID stops duplicate Work items. Ownership is an **Incarnation** (one life of the Harness process) and every run-scoped write carries the Work item's **Epoch**, which any change of ownership increments, so a stale process cannot write. Registration takes a recovery claim over every item that is `running`, `recovering` under a previous incarnation, or `resumable` and needing repair: a new incarnation, epoch + 1, state `recovering`, in which the write guard accepts only repair entries (interrupted tool results, the recovery marker) until the item moves to `running` or `blocked`. After an unclean death, running Work items become **suspects** and are resumed one at a time on probation; the crash limit is counted on solo resumption, and a crash during a solo recovery counts too. Past the limit the Work item is marked failed, or `blocked` when it carries a Correlation ID, so it cannot crash-loop the agent; a blocked item is itself the operator review, resolved with `pukumahi work unblock|retry|abandon`, and creates no Human request.

Because resuming can repeat a tool call, tools with side effects are journalled in the durable store: a record is written before the call and another with its result afterwards, and each call carries a stable idempotency key. On recovery, a call with a `started` record that never completed is marked unknown and is never re-run automatically; an approved call that never started is not interrupted and runs through the normal resume path. The model is told to check before retrying, or, where an unknown effect cannot be left to the model, the Work item is `blocked` for an operator. A parked Run resumes by a state transition of the same Work item, not a new one.

Details: `docs/design/execution.md`.

## Considered Options

- **Restart the Work item in a fresh Session.** Rejected because it wastes spend and repeats reasoning, and still needs the journal.
- **Fail the Work item and notify someone.** Rejected because every routine deploy or crash would need a human.
- **Retry interrupted calls automatically.** Rejected because few real tools are idempotent, and a duplicate email or payment cannot be undone.
- **A Human request for every blocked or poisoned item.** Dropped: a blocked item already shows its reason and is resolved by `pukumahi work`, so a second record would only duplicate it.
- **Wall-clock leases for ownership.** Rejected in favour of incarnations and epochs, which fence stale writers exactly.
