"""Delivery worker: claims outbox rows and delivers signed Results to allowlisted recipients.

Holds no database credentials; talks to the data service through its internal API only.
"""
