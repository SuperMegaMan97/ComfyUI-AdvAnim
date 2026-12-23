"""Shared advAnim output naming helpers."""
from contextlib import contextmanager
import os
import re
import shutil
import time
import uuid
from pathlib import Path


@contextmanager
def numbered_output_path(output_dir, prefix, extension):
    """Reserve the next {prefix}-NN.ext name, serializing concurrent saves.

    Each extension has its own sequence, so WEBM, AVIF and WEBP can each start
    at 01 while files of the same format remain monotonically numbered.
    Existing files are never overwritten.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    prefix = str(prefix or 'advAnim').strip()
    prefix = re.sub(r'[^A-Za-z0-9_.-]+', '_', prefix).strip('._-')[:100] or 'advAnim'
    extension = re.sub(r'[^A-Za-z0-9]+', '', str(extension).lstrip('.')).lower()
    if not extension:
        raise ValueError('advAnim: Output extension must contain letters or digits.')
    # Match the case-insensitive numbering scan, including on Linux.
    lock_path = output_dir / f'.{prefix.lower()}.{extension}.advanim-sequence.lock'
    deadline = time.monotonic() + 120.0
    fd = None
    while fd is None:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    f'advAnim: Timed out waiting for filename sequence lock: {lock_path.name}'
                )
            time.sleep(0.05)
    try:
        pattern = re.compile(r'^' + re.escape(prefix) + r'-(\d+)\.' + re.escape(extension) + r'$', re.IGNORECASE)
        highest = 0
        for item in output_dir.iterdir():
            match = pattern.match(item.name)
            if match and item.is_file():
                highest = max(highest, int(match.group(1)))
        final_path = output_dir / f'{prefix}-{highest + 1:02d}.{extension}'
        yield final_path
    finally:
        os.close(fd)
        try:
            lock_path.unlink()
        except FileNotFoundError:
            pass


def atomic_install_file(source_path, destination_path):
    """Install a completed file atomically, even across filesystem devices."""
    source_path = Path(source_path)
    destination_path = Path(destination_path)
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    staging = destination_path.with_name(
        f".{destination_path.name}.{uuid.uuid4().hex[:10]}.installing"
    )
    try:
        shutil.copy2(source_path, staging)
        if not staging.exists() or staging.stat().st_size == 0:
            raise RuntimeError(f"advAnim: Failed to stage completed output: {destination_path.name}")
        os.replace(staging, destination_path)
    finally:
        try:
            staging.unlink()
        except FileNotFoundError:
            pass
    return destination_path
