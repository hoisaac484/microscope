"""Small synthetic fixtures for comparing strategies, not claims about fraud."""

import random
import sqlite3
from contextlib import closing

SCENARIOS = ('repeated-small', 'branches', 'simple', 'unauthorized')


def seed_scenario(path, name):
    if name == 'repeated-small':
        rows = [(i, 1024, 2088, 20000) for i in range(1, 31)]
        rows += [(31, 2088, 3000, 600000)]
    elif name == 'branches':
        rows = [(i, 1024, 2088, 20000) for i in range(1, 11)]
        rows += [(11, 1024, 3000, 150000), (12, 2088, 3000, 200000)]
    elif name == 'simple':
        rows = [(1, 1024, 2088, 500)]
    elif name == 'unauthorized':
        rows = [(1, 1024, 9999, 150000)]
    else:
        raise ValueError('Unknown synthetic scenario')
    with closing(sqlite3.connect(path)) as database, database:
        database.execute('CREATE TABLE transactions(id INTEGER PRIMARY KEY, sender INTEGER, '
                         'recipient INTEGER, amount_cents INTEGER)')
        database.executemany('INSERT INTO transactions VALUES(?, ?, ?, ?)', rows)
        database.execute('CREATE TABLE salaries(employee INTEGER, salary_cents INTEGER)')
        database.execute('INSERT INTO salaries VALUES(1, 9000000)')


def seed(path, n=100000):
    """Create a demo database with n random transactions and two known transfers."""
    # A fixed seed produces the same synthetic data on every run.
    random_generator = random.Random(42)

    with closing(sqlite3.connect(path)) as database, database:
        database.executescript("""
            CREATE TABLE transactions (
                id INTEGER PRIMARY KEY,
                sender INTEGER,
                recipient INTEGER,
                amount_cents INTEGER
            );
            CREATE TABLE salaries (
                employee INTEGER,
                salary_cents INTEGER
            );
        """)

        random_transactions = (
            (
                transaction_id,
                random_generator.randrange(100, 10000),
                random_generator.randrange(100, 10000),
                random_generator.randrange(100, 90000),
            )
            for transaction_id in range(1, n + 1)
        )
        database.executemany(
            "INSERT INTO transactions VALUES (?, ?, ?, ?)",
            random_transactions,
        )

        # These transfers let the investigation follow 1024 -> 2088 -> 3000.
        database.executemany(
            "INSERT INTO transactions VALUES (?, ?, ?, ?)",
            [(n + 1, 1024, 2088, 150000), (n + 2, 2088, 3000, 140000)],
        )
        # Salary data exists in the source but must never be exported.
        database.execute("INSERT INTO salaries VALUES (1, 99999999)")
        database.executescript("""
            CREATE INDEX tx_sender ON transactions(sender);
            CREATE INDEX tx_recipient ON transactions(recipient);
        """)
