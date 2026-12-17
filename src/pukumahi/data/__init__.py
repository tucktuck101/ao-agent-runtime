"""The platform: one data service and one broker for every agent.

The data service routes by agent credential to a database per agent, through a bounded
connection pool per agent. It owns migrations, blobs, grants, Trigger intake, schedules, backup
and erasure, and never calls a model. The Harness never imports this package; it uses the HTTP
client in ``pukumahi.harness.storage``.
"""
