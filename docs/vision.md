# Always-On Agent — Foundational Runtime Template

> Original design brief, kept verbatim. Later decisions supersede parts of it; the current design is in [architecture.md](architecture.md). Superseded: building on the Pi SDK and "Pi native first" ([ADR-0003](adr/0003-own-python-harness-pi-as-reference.md)); the success criterion about adopting upstream Pi improvements; the three-layer split, which is now Application and Harness on a shared data platform; "standalone operation" and "minimal dependencies", since an agent needs the data platform ([ADR-0018](adr/0018-one-data-platform-per-factory.md)); and the single-agent scope, since agents are sized for a Software Factory coordinated by an external orchestrator ([ADR-0015](adr/0015-load-target-team-tier-external-orchestration.md)). The criterion that simple agents are built "primarily through YAML configuration" still holds, with `pukumahi deploy`.

## Vision

Develop a reusable, project-agnostic foundational template for building always-on AI agent applications using the Pi coding agent SDK.

The template provides the common architectural foundations required for persistent, autonomous agent operation, allowing developers to concentrate on an agent's purpose, domain-specific capabilities and application logic rather than repeatedly engineering the underlying runtime.

It is not intended to be a complete agent platform, orchestration engine or end-user application. It is a foundation upon which those applications can be built.

## Architecture

```mermaid
flowchart TB
    Humans
    External[External Systems]
    Triggers[Events and Schedules]

    subgraph Foundation[Foundational Agent Runtime]
        App[Application-specific Logic]
        Runtime[Always-On Runtime]
        Config[YAML Configuration]
        State[Persistent State]
        Pi[Pi Coding Agent SDK]
        Skills
        Tools
        Extensions
    end

    Providers[LLM Providers]

    Humans <--> Runtime
    External <--> Runtime
    Triggers --> Runtime
    App --> Runtime
    Config --> Runtime
    Runtime <--> State
    Runtime --> Pi
    Pi --> Skills
    Pi --> Tools
    Pi --> Extensions
    Pi --> Providers
```

## Foundational capabilities

The template provides capabilities that are applicable to any always-on agent application, regardless of its purpose.

| Capability | Description |
|---|---|
| Agent lifecycle | Initialisation, persistent operation, suspension, recovery and shutdown. |
| Agentic execution | Native Pi-powered reasoning, tool execution and context management. |
| Declarative configuration | YAML-based definition of agent behaviour and capabilities. |
| Persistent objectives | Support for ongoing goals beyond individual tasks or conversations. |
| Event-driven operation | Respond to internal and external events. |
| Scheduled execution | Perform activities at defined times or intervals. |
| Interactive communication | Receive instructions and communicate results with humans, agents and external systems. |
| Interruptible execution | Support for steering, cancellation and changes in priorities. |
| State management | Maintain operational state across execution cycles and restarts. |
| Configurable memory | Support different memory and persistence strategies. |
| Extensibility | Incorporate application-specific logic, skills, tools and extensions. |
| Human-in-the-loop | Request clarification, decisions and approvals where required. |
| Observability | Expose operational behaviour, execution outcomes and diagnostic information. |
| Security | Establish boundaries around capabilities, permissions and resource access. |

## Separation of concerns

The architecture consists of three distinct layers.

### Application layer

Project-specific — implemented by the developer

- Business logic
- Domain knowledge
- Objectives
- Specialist capabilities
- Application integrations
- Custom behaviours

### Always-on runtime

Reusable — provided by the foundational template

- Lifecycle management
- Configuration
- Event handling
- State management
- Scheduling
- Communication
- Persistence
- Observability

### Pi coding agent SDK

Upstream — reused rather than reimplemented

- Agentic reasoning
- Model integration
- Context management
- Session management
- Tool execution
- Skills and extensions

## Configuration and extensibility

The foundational runtime should be configurable through YAML, while allowing developers to extend its behaviour programmatically.

Configuration should enable common agent behaviours without requiring changes to the underlying runtime. However, developers should not be constrained to capabilities that can be expressed through YAML alone.

The template should support custom application logic, event handlers, integrations, operational behaviours and Pi extensions.

Where appropriate, foundational components should be replaceable or extensible without requiring changes to unrelated components.

## Application examples

The same foundational template could support substantially different applications.

| Application | Agent responsibilities |
|---|---|
| Personal assistant | Manage communications, schedules and personal tasks. |
| Social media manager | Research, generate and manage content. |
| SRE agent | Monitor infrastructure, investigate incidents and coordinate remediation. |
| Cybersecurity agent | Analyse security events and identify threats. |
| Research agent | Continuously monitor and investigate defined topics. |
| Software engineering agent | Maintain repositories, investigate issues and implement changes. |
| Business automation agent | Monitor and execute business processes. |
| Agent management platform | Provision, configure and coordinate specialist agents. |
| Job search agent | Discover, evaluate and track employment opportunities. |

None of these application domains should influence the fundamental design of the template.

## Design principles

- **Project agnostic:** No dependency on a particular application, domain or platform.
- **Extensibility by design:** Developers can introduce new behaviours without rewriting the foundation.
- **Pi native first:** Reuse upstream harness capabilities wherever possible.
- **Configuration first:** Prefer declarative configuration for common behaviours.
- **Convention over restriction:** Provide sensible defaults without unnecessarily constraining developers.
- **Modularity:** Foundational components have clearly defined responsibilities.
- **Standalone operation:** An agent does not require external management infrastructure to function.
- **Deterministic operations:** Separate conventional operational logic from LLM-driven reasoning.
- **Deployment portability:** Avoid coupling application logic to a particular hosting environment.
- **Minimal dependencies:** Introduce architectural complexity only where justified.
- **Secure by design:** Establish explicit execution, identity and permission boundaries.

## Deployment model

Docker is the initial supported deployment environment. Each agent application is independently deployable and maintains its own operational lifecycle.

The template should not be architecturally coupled to Docker-specific functionality, allowing alternative deployment environments to be supported later.

## Non-goals

The foundational template is not intended to provide a complete:

- Web UI or conversational interface.
- Multi-agent management platform.
- Workflow orchestration engine.
- Centralised knowledge management system.
- Application-specific integration framework.
- Distributed container orchestration platform.

These are potential applications or extensions built upon the foundation.

## Success criteria

The foundational template is successful when:

- A developer can start a new always-on agent project without rebuilding the underlying runtime.
- Simple agents can be created primarily through YAML configuration and native Pi capabilities.
- Complex applications can introduce custom logic without being restricted by the template.
- Multiple unrelated projects can reuse the same foundation.
- Upstream Pi improvements can be adopted without substantial architectural changes.
- Agents can operate independently or become components within larger systems.

## Scope

The initial deliverable is a reusable foundational project template, built around the base Pi coding agent SDK, with Docker as its initial deployment environment.

Specific implementation technologies, storage mechanisms, communication protocols and extension contracts remain open design decisions.

**The template provides everything that makes an agent always-on. The developer provides everything that makes the agent useful for a particular purpose.**
