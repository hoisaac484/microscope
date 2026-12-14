"""Shared local Archil configuration without SDK imports or shell execution."""

import os
import shlex
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETTING_NAMES = {'ARCHIL_API_KEY', 'ARCHIL_REGION'}


def load_archil_environment(project_root=None):
    """Read optional .env settings; explicit environment variables take priority."""
    load_settings(SETTING_NAMES, project_root)
    os.environ.setdefault('ARCHIL_REGION', 'aws-us-east-1')
    if not os.environ.get('ARCHIL_API_KEY'):
        raise RuntimeError('Set ARCHIL_API_KEY in your environment or local .env')


def load_settings(names, project_root=None):
    """Load only the requested names, without exposing values or evaluating shell."""
    root = Path(project_root) if project_root is not None else ROOT
    environment_file = root / '.env'
    if environment_file.is_file():
        for line in environment_file.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            if line.startswith('export '):
                line = line[7:].lstrip()
            name, separator, value = line.partition('=')
            name = name.strip()
            if not separator or name not in names:
                continue
            # Parse quoting and comments; never evaluate substitutions or commands.
            try:
                parts = shlex.split(value, comments=True)
            except ValueError:
                raise ValueError(f'Invalid {name} setting in .env') from None
            if len(parts) > 1:
                raise ValueError(f'Invalid {name} setting in .env')
            os.environ.setdefault(name, parts[0] if parts else '')
