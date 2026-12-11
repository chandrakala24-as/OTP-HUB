"""After every `migrate`: keep the hub's tables private on Supabase.

Supabase publishes tables in the `public` schema through its Data API (PostgREST), where the
`anon` and `authenticated` roles can reach them with the project's public anon key. The hub
talks to PostgreSQL directly and needs none of that, so after each migration it switches on
Row Level Security (no policies = no rows for those roles) and revokes their privileges on
every hub table. The hub connects as the tables' owner, which RLS does not restrict.
On a plain PostgreSQL server without those roles this only enables RLS, which is harmless.
"""

from __future__ import annotations

from typing import Any

from django.apps import AppConfig, apps
from django.db import connections
from django.db.models.signals import post_migrate
from django.dispatch import receiver

SUPABASE_API_ROLES = ("anon", "authenticated")


def hub_tables() -> list[str]:
    return [model._meta.db_table for model in apps.get_app_config("hub").get_models()] + ["django_migrations"]


def lock_down_tables(using: str = "default") -> list[str]:
    """Enable RLS and revoke Data API access on the hub's tables. Returns the tables changed."""
    connection = connections[using]
    if connection.vendor != "postgresql":
        return []
    quote = connection.ops.quote_name
    done: list[str] = []
    with connection.cursor() as cursor:
        cursor.execute("SELECT rolname FROM pg_roles WHERE rolname = ANY(%s)", [list(SUPABASE_API_ROLES)])
        roles = [row[0] for row in cursor.fetchall()]
        for table in hub_tables():
            cursor.execute("SELECT to_regclass(%s)", [table])
            if cursor.fetchone()[0] is None:
                continue
            cursor.execute(f"ALTER TABLE {quote(table)} ENABLE ROW LEVEL SECURITY")
            for role in roles:
                cursor.execute(f"REVOKE ALL ON TABLE {quote(table)} FROM {quote(role)}")
                cursor.execute("SELECT pg_get_serial_sequence(%s, 'id')", [table])
                sequence = cursor.fetchone()[0]
                if sequence:
                    cursor.execute(f"REVOKE ALL ON SEQUENCE {sequence} FROM {quote(role)}")
            done.append(table)
    return done


@receiver(post_migrate)
def _after_migrate(sender: AppConfig, using: str = "default", **kwargs: Any) -> None:
    if sender.name == "hub":
        lock_down_tables(using)
