"""Ingress gateway: the public listener, inbound Channel adapters and limits.

Holds no database credentials. Forwards verified requests to the data service with a signed
assertion; never imports the database access code of ``ao_data``.
"""
