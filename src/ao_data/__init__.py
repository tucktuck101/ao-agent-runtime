"""The platform: one data service, gateway, delivery worker and broker for every agent.

The data service routes by agent credential to a database per agent behind PgBouncer. It owns
migrations, blobs, grants, Trigger intake, schedules, checkpoints and erasure, and never calls a
model. The Harness never imports this package; it uses the HTTP client in ``ao_harness.storage``.
"""
