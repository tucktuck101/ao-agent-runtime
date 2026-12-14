"""Data engine and data service: the Data layer behind the Harness.

Owns PostgreSQL access, migrations, pgmq queues, blobs and grants. The Harness never
imports this package; it uses the HTTP client in ``ao_harness.storage``.
"""
