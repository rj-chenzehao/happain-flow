"""Compare application data and schema for a local PostgreSQL migration."""

import argparse
import hashlib
import os
import re

import psycopg
from psycopg import sql

TABLES = """
SELECT n.nspname, c.relname FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p') AND n.nspname NOT IN ('pg_catalog', 'information_schema')
  AND n.nspname NOT LIKE 'pg_toast%'
  AND NOT EXISTS (SELECT FROM pg_depend d WHERE d.classid = 'pg_class'::regclass
                  AND d.objid = c.oid AND d.deptype = 'e')
ORDER BY n.nspname COLLATE "C", c.relname COLLATE "C"
"""

CATALOG = {
    "columns": """SELECT attname, format_type(atttypid, atttypmod), attnotnull,
                         attidentity, attgenerated, pg_get_expr(adbin, adrelid)
                  FROM pg_attribute LEFT JOIN pg_attrdef ON adrelid=attrelid AND adnum=attnum
                  WHERE attrelid=%s::regclass AND attnum>0 AND NOT attisdropped ORDER BY attnum""",
    "constraints": """SELECT conname, pg_get_constraintdef(oid), convalidated
                       FROM pg_constraint WHERE conrelid=%s::regclass ORDER BY conname COLLATE "C" """,
    "indexes": """SELECT pg_get_indexdef(indexrelid), indisvalid, indisready
                  FROM pg_index WHERE indrelid=%s::regclass ORDER BY pg_get_indexdef(indexrelid) COLLATE "C" """,
}


def normalize_constraints(constraints):
    # PostgreSQL patch releases can deparse varchar arrays with either one
    # cast for the array or a separate text cast on every constant.
    def normalize(definition):
        def cast_array(match):
            values = re.sub(
                r"('(?:[^']|'')*')::character varying", r"\1::text", match[1]
            )
            return f"ARRAY[{values}]"

        definition = re.sub(r"\(ARRAY\[([^\]]+)\]\)::text\[\]", cast_array, definition)
        return re.sub(
            r"\(('(?:[^']|'')*')::character varying\)::text", r"\1::text", definition
        )

    return [
        (name, normalize(definition), valid) for name, definition, valid in constraints
    ]


def digest(connection, table):
    hashes = hashlib.sha256()
    count = 0
    with connection.cursor(name="migration_rows") as cursor:
        cursor.execute(
            sql.SQL(
                'SELECT to_jsonb(t)::text AS rowdata FROM ONLY {} AS t ORDER BY to_jsonb(t)::text COLLATE "C"'
            ).format(table)
        )
        for (value,) in cursor:
            hashes.update(value.encode() + b"\n")
            count += 1
    return count, hashes.hexdigest()


def compare(source, target):
    for connection in (source, target):
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        connection.execute("SET TIME ZONE 'UTC'")
        connection.execute("SET DateStyle TO ISO, YMD")
        connection.execute("SET IntervalStyle TO postgres")
    tables = source.execute(TABLES).fetchall()
    if tables != target.execute(TABLES).fetchall():
        raise SystemExit("Application table inventory differs")

    mismatches = []
    rows = 0
    for schema, name in tables:
        table = sql.Identifier(schema, name)
        for kind, query in CATALOG.items():
            args = (table.as_string(source),)
            left = source.execute(query, args).fetchall()
            right = target.execute(query, args).fetchall()
            if kind == "constraints":
                left, right = normalize_constraints(left), normalize_constraints(right)
            if left != right:
                mismatches.append(f"{schema}.{name}: {kind}")
        left, right = digest(source, table), digest(target, table)
        if left != right:
            mismatches.append(
                f"{schema}.{name}: contents ({left[0]} versus {right[0]} rows)"
            )
        rows += left[0]

    sequence_query = """
    SELECT s.schemaname, s.sequencename, s.data_type::text, s.start_value, s.min_value,
           s.max_value, s.increment_by, s.cycle, s.cache_size, s.last_value
    FROM pg_sequences s JOIN pg_namespace n ON n.nspname=s.schemaname
    JOIN pg_class c ON c.relname=s.sequencename AND c.relnamespace=n.oid
    WHERE NOT EXISTS (SELECT FROM pg_depend d WHERE d.classid='pg_class'::regclass
                      AND d.objid=c.oid AND d.deptype='e')
    ORDER BY s.schemaname COLLATE "C", s.sequencename COLLATE "C"
    """
    sequences = source.execute(sequence_query).fetchall()
    if sequences != target.execute(sequence_query).fetchall():
        mismatches.append("sequence definitions or positions")
    else:
        for schema, name, *_ in sequences:
            query = sql.SQL("SELECT last_value, is_called FROM {}").format(
                sql.Identifier(schema, name)
            )
            if source.execute(query).fetchone() != target.execute(query).fetchone():
                mismatches.append(f"{schema}.{name}: sequence call state")
    if mismatches:
        raise SystemExit("\n".join(mismatches))
    print(f"Matched {len(tables)} tables, {rows:,} rows and {len(sequences)} sequences")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database")
    parser.add_argument("--source-port", type=int, default=5432)
    parser.add_argument("--source-user", default="root")
    parser.add_argument("--target-port", type=int, default=55432)
    args = parser.parse_args()
    options = {"host": "127.0.0.1", "dbname": args.database, "connect_timeout": 5}
    with (
        psycopg.connect(
            **options,
            port=args.source_port,
            user=args.source_user,
            password=os.environ["HAPPAIN_VERIFY_SOURCE_PASSWORD"],
        ) as source,
        psycopg.connect(
            **options,
            port=args.target_port,
            user="root",
            password=os.environ["HAPPAIN_VERIFY_TARGET_PASSWORD"],
        ) as target,
    ):
        compare(source, target)
        for label, connection in (("source", source), ("target", target)):
            extensions = connection.execute(
                "SELECT extname, extversion FROM pg_extension ORDER BY extname"
            ).fetchall()
            print(
                f"{label} extensions: "
                + ", ".join(f"{name}={version}" for name, version in extensions)
            )


if __name__ == "__main__":
    main()
