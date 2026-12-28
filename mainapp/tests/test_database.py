"""Tests for environment-driven database configuration."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from mathllm.settings import BASE_DIR, _database_config


class DatabaseConfigTests(SimpleTestCase):
    @patch.dict(
        os.environ,
        {"DB_ENGINE": "sqlite3", "DB_NAME": ""},
        clear=False,
    )
    def test_default_sqlite_database(self):
        config = _database_config()
        self.assertEqual(config["ENGINE"], "django.db.backends.sqlite3")
        self.assertEqual(config["NAME"], BASE_DIR / "db.sqlite3")

    @patch.dict(
        os.environ,
        {"DB_ENGINE": "sqlite3", "DB_NAME": "custom.sqlite3"},
        clear=False,
    )
    def test_sqlite_custom_name(self):
        config = _database_config()
        self.assertEqual(config["NAME"], BASE_DIR / "custom.sqlite3")

    @patch.dict(
        os.environ,
        {"DB_ENGINE": "SQLite3", "DB_NAME": str(Path.cwd() / "absolute.sqlite3")},
        clear=False,
    )
    def test_sqlite_accepts_case_insensitive_engine_and_absolute_path(self):
        config = _database_config()
        self.assertEqual(config["ENGINE"], "django.db.backends.sqlite3")
        self.assertEqual(config["NAME"], Path.cwd() / "absolute.sqlite3")

    @patch.dict(
        os.environ,
        {
            "DB_ENGINE": "postgresql",
            "DB_NAME": "mathllm",
            "DB_USER": "mathllm",
            "DB_PASSWORD": " p@ss word ",
            "DB_HOST": "db.example.com",
            "DB_PORT": "6543",
            "DB_CONN_MAX_AGE": "60",
        },
        clear=False,
    )
    def test_postgresql_database(self):
        config = _database_config()
        self.assertEqual(config["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(config["NAME"], "mathllm")
        self.assertEqual(config["USER"], "mathllm")
        self.assertEqual(config["PASSWORD"], " p@ss word ")
        self.assertEqual(config["HOST"], "db.example.com")
        self.assertEqual(config["PORT"], 6543)
        self.assertEqual(config["CONN_MAX_AGE"], 60)

    @patch.dict(
        os.environ,
        {"DB_ENGINE": "postgres", "DB_NAME": "mathllm"},
        clear=False,
    )
    def test_postgresql_defaults(self):
        config = _database_config()
        self.assertEqual(config["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(config["USER"], "")
        self.assertEqual(config["PASSWORD"], "")
        self.assertEqual(config["HOST"], "localhost")
        self.assertEqual(config["PORT"], 5432)
        self.assertEqual(config["CONN_MAX_AGE"], 0)

    @patch.dict(
        os.environ,
        {"DB_ENGINE": "postgresql"},
        clear=False,
    )
    def test_postgresql_requires_database_name(self):
        with self.assertRaises(ImproperlyConfigured):
            _database_config()

    @patch.dict(
        os.environ,
        {"DB_ENGINE": "mongodb"},
        clear=False,
    )
    def test_unknown_engine_is_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            _database_config()