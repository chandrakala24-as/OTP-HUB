"""Supabase specifics: connection settings for its direct and pooled endpoints, and keeping the hub's
tables out of Supabase's public Data API."""

from __future__ import annotations

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.db import connection

from hub.signals import SUPABASE_API_ROLES, hub_tables, lock_down_tables
from otphub.settings import database_settings

REF = "abcdefghijklmnopqrst"  # a made-up 20-character project ref


def test_direct_connection_is_encrypted() -> None:
    config = database_settings(f"postgresql://postgres:secret@db.{REF}.supabase.co:5432/postgres")
    assert config["ENGINE"] == "django.db.backends.postgresql"
    assert config["HOST"] == f"db.{REF}.supabase.co" and config["PORT"] == 5432
    assert config["OPTIONS"]["sslmode"] == "require"
    assert config["CONN_HEALTH_CHECKS"] is True
    assert not config.get("DISABLE_SERVER_SIDE_CURSORS")


def test_session_pooler_is_encrypted_and_keeps_prepared_statements() -> None:
    url = f"postgresql://postgres.{REF}:secret@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"
    config = database_settings(url)
    assert config["USER"] == f"postgres.{REF}" and config["OPTIONS"]["sslmode"] == "require"
    assert "prepare_threshold" not in config["OPTIONS"]


def test_transaction_pooler_disables_server_side_state() -> None:
    url = f"postgresql://postgres.{REF}:secret@aws-0-ap-south-1.pooler.supabase.com:6543/postgres"
    config = database_settings(url)
    assert config["DISABLE_SERVER_SIDE_CURSORS"] is True
    assert config["OPTIONS"]["prepare_threshold"] is None


def test_only_postgresql_is_accepted() -> None:
    with pytest.raises(ImproperlyConfigured):
        database_settings("mysql://u:p@localhost/db")


@pytest.mark.skipif(connection.vendor != "postgresql", reason="needs PostgreSQL (set TEST_DATABASE_URL)")
def test_hub_tables_are_closed_to_the_supabase_data_api(db: None) -> None:
    with connection.cursor() as cursor:
        for role in SUPABASE_API_ROLES:  # what every Supabase project has; rolled back with the test
            cursor.execute(f"CREATE ROLE {role} NOLOGIN")
            cursor.execute(f"GRANT ALL ON ALL TABLES IN SCHEMA public TO {role}")  # Supabase's default grants
        assert set(lock_down_tables()) == set(hub_tables())
        for table in hub_tables():
            cursor.execute("SELECT relrowsecurity FROM pg_class WHERE oid = to_regclass(%s)", [table])
            assert cursor.fetchone()[0] is True, table
            for role in SUPABASE_API_ROLES:
                cursor.execute("SELECT has_table_privilege(%s, %s, 'SELECT')", [role, table])
                assert cursor.fetchone()[0] is False, (role, table)
