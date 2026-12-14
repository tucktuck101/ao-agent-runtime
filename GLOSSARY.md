# Always-On Agent Harness

The **Harness** keeps an agent running continuously. It turns things that happen outside into work for the agent.

## Language

**Harness**:
The always-on agent engine this project provides. It runs the agent loop and has the always-on capabilities built in.
_Avoid_: Runtime, wrapper, SDK, Pi

**Application**:
What one project builds on the **Harness** to give its agent a purpose: configuration, skills, extensions and tools.
_Avoid_: App layer, plugin, user code

**Trigger**:
Something that happened outside the agent and may need its attention: an inbound message, an external event or a schedule firing.
_Avoid_: Event (when meaning the cause), signal

**Work item**:
A unit of work the runtime hands to the agent because of a **Trigger**. It has a priority and a delivery mode: steer the current **Run**, follow after it, or wait in the queue.
_Avoid_: Task, job, request

**Run**:
The agent processing one **Work item**, from handing it over until the agent has settled with no automatic work left.
_Avoid_: Turn, execution, invocation

**Session**:
The conversation history a **Run** takes place in. Several **Runs** can share one **Session**.
_Avoid_: Conversation, thread, context, chat

**Session strategy**:
The rule that decides which **Session** a **Work item** joins: a fresh one, or an existing one continued by a shared key.
_Avoid_: Memory strategy, context policy

**Extension**:
A unit of **Application** code that registers tools, hooks, **Triggers** and schedules with the **Harness**.
_Avoid_: Plugin, module, add-on

**Channel**:
A way for people or systems to reach the agent: it delivers **Triggers** in and carries results and requests out.
_Avoid_: Interface, connector, integration, adapter

**Human request**:
A question or approval the agent needs from a person before it can continue. It is answered through a **Channel**, or falls back to a default when it expires.
_Avoid_: Prompt, ask, interrupt, HITL request

**Parked run**:
A **Run** suspended while it waits on a **Human request**. The answer arrives as a **Work item** that resumes the **Run**'s **Session**.
_Avoid_: Paused, blocked, waiting run

**Objective**:
A standing goal the agent pursues across many **Runs**. It has a status and accumulates progress notes, and may be reviewed on a schedule.
_Avoid_: Goal, task, mission, target
