"""Egress broker: credential broker and egress proxy, the only route out of tool runners.

Applies per-agent destination allowlists, injects credentials, and allows approval-gated
effects only against a Permit. Has no database access; it authorises through the data service.
"""
