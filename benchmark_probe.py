"""Remote telemetry wrapper. Execute the original worker without changing it."""

import json
import os
import platform
import resource
import runpy
import sys
import time
from pathlib import Path


def read_optional(path):
    try:
        return Path(path).read_text().strip()
    except FileNotFoundError:
        return None


def main():
    stage = int(sys.argv[1])
    require_previous_stage = sys.argv[2] == '1'
    root = Path('/mnt/archil')
    previous_stage_present = (root / 'stage1-proof.txt').exists()
    if require_previous_stage and not previous_stage_present:
        raise RuntimeError('Stage one state did not persist')

    sys.argv = [str(root / 'worker.py'), str(root / 'data.json'), str(stage)]
    started = time.perf_counter()
    runpy.run_path(str(root / 'worker.py'), run_name='__main__')
    worker_elapsed = time.perf_counter() - started
    if stage == 1:
        (root / 'stage1-proof.txt').write_text('Stage one completed')

    memory_kib = int(next(line.split()[1] for line in Path('/proc/meminfo').read_text().splitlines()
                          if line.startswith('MemTotal:')))
    measurements = {
        'python': platform.python_version(),
        'cpu_count': os.cpu_count(),
        'cpu_affinity_count': len(os.sched_getaffinity(0)),
        'memory_total_mib': memory_kib / 1024,
        'cgroup_cpu_max': read_optional('/sys/fs/cgroup/cpu.max'),
        'cgroup_memory_max': read_optional('/sys/fs/cgroup/memory.max'),
        'worker_elapsed_s': worker_elapsed,
        'process_peak_rss_kib': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        'previous_stage_present': previous_stage_present,
    }
    (root / 'metrics.json').write_text(json.dumps(measurements))


if __name__ == '__main__':
    main()
