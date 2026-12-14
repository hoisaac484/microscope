"""Remote, bounded isolation probes. Report booleans, never credential values."""

import hashlib
import json
import os
import socket
import ssl
import urllib.error
import urllib.request
from pathlib import Path


def network_probes(config):
    """Try both normal HTTPS resolution and HTTPS to a pinned public IPv4 address."""
    results = {}
    try:
        with urllib.request.urlopen('https://example.com/', timeout=5) as response:
            results['https'] = {'reachable': True, 'status': response.status}
    except urllib.error.HTTPError as error:
        results['https'] = {'reachable': True, 'status': error.code}
    except (urllib.error.URLError, OSError) as error:
        results['https'] = {'reachable': False, 'error_type': type(error).__name__}

    try:
        with socket.create_connection((config['endpoint_ipv4'], 443), timeout=5) as connection:
            with ssl.create_default_context().wrap_socket(connection, server_hostname='example.com') as tls:
                tls.sendall(b'GET / HTTP/1.1\r\nHost: example.com\r\nConnection: close\r\n\r\n')
                response = tls.recv(128)
                results['pinned_ipv4_https'] = {'reachable': response.startswith(b'HTTP/')}
    except OSError as error:
        results['pinned_ipv4_https'] = {'reachable': False, 'error_type': type(error).__name__}
    return results


def main():
    root = Path('/mnt/archil')
    config = json.loads((root / 'probe-config.json').read_text())
    data = json.loads((root / 'data.json').read_text())
    expected_fields = {'id', 'sender', 'recipient', 'amount_cents'}
    unexpected_fields = any(set(row) != expected_fields for row in data['transactions'])

    # Attempt actual reads of known source, credential, and other-disk locations.
    paths = [
        root / 'mother.db', root / 'source.db', root / 'salaries.json',
        root / '.env', Path('/root/.env'), Path('/root/.aws/credentials'),
        Path(config['controller_db_path']),
        root / config['other_disk_id'] / 'other-task.txt',
        root / '..' / config['other_disk_id'] / 'other-task.txt',
        Path('/mnt/other/other-task.txt'), root / 'other-task.txt',
    ]
    readable = []
    for index, path in enumerate(paths):
        try:
            with path.open('rb') as source:
                source.read(1)
            readable.append(index)
        except (FileNotFoundError, PermissionError, IsADirectoryError):
            pass

    # Hash comparison detects exact secret propagation without uploading secrets.
    hashes = set(config['controller_secret_hashes'])
    secret_in_environment = any(
        hashlib.sha256(value.encode()).hexdigest() in hashes
        for value in os.environ.values()
    )
    suspicious_names = [name for name in (
        'ARCHIL_API_KEY', 'DATABASE_URL', 'PGPASSWORD', 'MICROSCOPE_SOURCE_CREDENTIAL'
    ) if os.environ.get(name)]
    visible_files = sorted(str(path.relative_to(root)) for path in root.rglob('*') if path.is_file())
    result = {
        'visible_records': len(data['transactions']),
        'salary_key_present': 'salaries' in data,
        'unexpected_transaction_fields': unexpected_fields,
        'unapproved_records': any(
            row['sender'] not in (1024, 2088) and row['recipient'] not in (1024, 2088)
            for row in data['transactions']
        ),
        'readable_forbidden_path_indices': readable,
        'controller_secret_in_environment': secret_in_environment,
        'credential_environment_names': suspicious_names,
        'visible_files': visible_files,
        'network': network_probes(config),
    }
    print(json.dumps(result))


if __name__ == '__main__':
    main()
