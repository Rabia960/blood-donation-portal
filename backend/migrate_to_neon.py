
import getpass
from pathlib import Path
from sqlalchemy import create_engine, MetaData, Table, select, func, text
from sqlalchemy.engine import make_url

SOURCE = Path(__file__).with_name("lifeflow.db")

TABLES = [
    "donors",
    "centers",
    "blood_requests",
    "inventory",
    "appointments",
    "donations",
    "notifications",
]

def main():
    if not SOURCE.exists():
        raise FileNotFoundError(f"Source database not found: {SOURCE}")

    raw_url = getpass.getpass("Paste your Neon connection string (hidden): ").strip()
    if raw_url.startswith("postgres://"):
        raw_url = raw_url.replace("postgres://", "postgresql+psycopg://", 1)
    elif raw_url.startswith("postgresql://"):
        raw_url = raw_url.replace("postgresql://", "postgresql+psycopg://", 1)

    url = make_url(raw_url)
    print(f"\nDestination host: {url.host}")
    if not url.host or "neon" not in url.host.lower():
        raise ValueError("This does not look like a Neon database host. Stopping.")

    source_engine = create_engine(f"sqlite:///{SOURCE.as_posix()}")
    target_engine = create_engine(raw_url, pool_pre_ping=True)

    source_meta = MetaData()
    target_meta = MetaData()

    try:
        source_meta.reflect(bind=source_engine)
        target_meta.reflect(bind=target_engine)

        with source_engine.connect() as src, target_engine.begin() as dst:
            for name in TABLES:
                if name not in source_meta.tables:
                    raise RuntimeError(f"Missing source table: {name}")
                if name not in target_meta.tables:
                    raise RuntimeError(f"Missing Neon table: {name}")

                source_table = source_meta.tables[name]
                target_table = target_meta.tables[name]

                source_columns = set(source_table.c.keys())
                target_columns = set(target_table.c.keys())

                if not source_columns.issubset(target_columns):
                    missing = source_columns - target_columns
                    raise RuntimeError(
                        f"{name}: Neon is missing columns: {missing}"
                    )

                existing = dst.execute(
                    select(func.count()).select_from(target_table)
                ).scalar_one()

                if existing:
                    raise RuntimeError(
                        f"Neon table '{name}' already has {existing} records. "
                        "Nothing was migrated. Stopping to prevent duplicates."
                    )

            print("\nNeon tables are empty. Ready to migrate:")
            for name in TABLES:
                table = source_meta.tables[name]
                count = src.execute(
                    select(func.count()).select_from(table)
                ).scalar_one()
                print(f"{name}: {count} records")

            confirm = input(
                "\nType MIGRATE to transfer these records into Neon: "
            ).strip()

            if confirm != "MIGRATE":
                print("Cancelled. No records were transferred.")
                return

            for name in TABLES:
                source_table = source_meta.tables[name]
                target_table = target_meta.tables[name]

                rows = src.execute(select(source_table)).mappings().all()

                if rows:
                    data = [
                        {
                            column: row[column]
                            for column in source_table.c.keys()
                        }
                        for row in rows
                    ]
                    dst.execute(target_table.insert(), data)

                print(f"Transferred {len(rows)} records into {name}")

            # Reset PostgreSQL ID sequences after copying explicit IDs.
            for name in TABLES:
                sequence = dst.execute(
                    text("SELECT pg_get_serial_sequence(:table_name, 'id')"),
                    {"table_name": name},
                ).scalar_one()

                if sequence:
                    max_id = dst.execute(
                        text(f'SELECT COALESCE(MAX(id), 1) FROM "{name}"')
                    ).scalar_one()

                    has_rows = dst.execute(
                        text(f'SELECT EXISTS(SELECT 1 FROM "{name}")')
                    ).scalar_one()

                    dst.execute(
                        text(
                            "SELECT setval(CAST(:sequence AS regclass), "
                            ":max_id, :has_rows)"
                        ),
                        {
                            "sequence": sequence,
                            "max_id": max_id,
                            "has_rows": has_rows,
                        },
                    )

        print("\nSUCCESS! All records were transferred to Neon.")

    finally:
        source_engine.dispose()
        target_engine.dispose()


if __name__ == "__main__":
    main()
