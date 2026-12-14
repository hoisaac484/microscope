"""Small synthetic fixtures for comparing strategies, not claims about fraud."""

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
