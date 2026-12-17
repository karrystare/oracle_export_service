"""The service's schema, as numbered migrations. Later tickets append to this list; never edit a released one."""

from export_service.adapters.sqlite.migrations import Migration

MIGRATIONS: list[Migration] = []
