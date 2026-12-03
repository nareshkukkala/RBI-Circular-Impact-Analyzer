import unittest

from circular_app.database import PostgresConnection, PostgresRow


class _RawCursor:
    description = (("value",), ("label",))

    def __init__(self):
        self.statement = None

    def execute(self, statement, params):
        self.statement = statement

    def fetchone(self):
        return (7, "example")


class _RawConnection:
    def __init__(self):
        self.raw_cursor = _RawCursor()

    def cursor(self):
        return self.raw_cursor


class PostgresRowTests(unittest.TestCase):
    def test_connection_adapter_preserves_scalar_query_values(self):
        raw = _RawConnection()
        row = PostgresConnection(raw).execute("SELECT 7 AS value, 'example' AS label").fetchone()

        self.assertEqual(raw.raw_cursor.statement, "SELECT 7 AS value, 'example' AS label")
        self.assertEqual(row[0], 7)
        self.assertEqual(row[1], "example")

    def test_ignore_translation_keeps_returning_clause_last(self):
        raw = _RawConnection()
        PostgresConnection(raw).execute(
            "INSERT OR IGNORE INTO example (id) VALUES (?) RETURNING id", (7,),
        )

        self.assertEqual(
            raw.raw_cursor.statement,
            "INSERT INTO example (id) VALUES (%s) ON CONFLICT DO NOTHING RETURNING id",
        )

    def test_postgres_translation_accepts_typed_nullable_predicates(self):
        raw = _RawConnection()
        PostgresConnection(raw).execute(
            "SELECT (CAST(? AS INTEGER) IS NULL OR revision = ?)", (None, None),
        )

        self.assertEqual(
            raw.raw_cursor.statement,
            "SELECT (CAST(%s AS INTEGER) IS NULL OR revision = %s)",
        )

    def test_row_supports_named_and_positional_access_without_scalar_unpacking(self):
        row = PostgresRow(("value", "label"), (7, "example"))

        self.assertEqual(row[0], 7)
        self.assertEqual(row["value"], 7)
        self.assertEqual(dict(row), {"value": 7, "label": "example"})
        self.assertEqual(tuple(row), ("value", "label"))
