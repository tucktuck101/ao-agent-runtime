"""Egress broker: credential broker, egress proxy and delivery module.

The only route out of tool runners. Applies per-agent destination allowlists, injects effect
credentials, and allows approval-gated effects only against a Permit bound to the canonical
operation. Its delivery module claims outbox rows and delivers signed Results. Has no database
access; it authorises through the data service.
"""
