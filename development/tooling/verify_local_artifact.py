"""Verify every byte/member of a supplied local candidate; never infer runtime parity."""
import argparse
import hashlib
import json
import os
import re
import stat
from pathlib import Path
import zipfile


def digest(stream):
    result = hashlib.sha256()
    while block := stream.read(1024 * 1024):
        result.update(block)
    return result.hexdigest()


def file_identity(stat):
    """Identify the opened object and detect writes during this bounded check."""
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def valid_digest(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) is not None


def valid_length(value, minimum=0):
    return type(value) is int and value >= minimum


def validate_inventory(inventory):
    # A JSON boolean or float can compare equal to an integer in Python. Do not
    # turn malformed or empty evidence into a successful artifact receipt.
    if not isinstance(inventory, dict):
        raise ValueError('Invalid expected artifact inventory')
    artifact = inventory.get('artifact')
    if not isinstance(artifact, dict) or not valid_length(artifact.get('bytes'), 1) or not valid_digest(artifact.get('sha256')):
        raise ValueError('Invalid expected artifact identity')
    expected = inventory.get('members')
    count = inventory.get('memberCount')
    if not isinstance(expected, list) or not valid_length(count, 1) or len(expected) != count:
        raise ValueError('Incomplete or ambiguous expected member inventory')
    names = set()
    for row in expected:
        if (not isinstance(row, dict) or not isinstance(row.get('path'), str) or not row['path']
                or not valid_length(row.get('bytes')) or not valid_digest(row.get('sha256'))
                or row['path'] in names):
            raise ValueError('Incomplete or ambiguous expected member inventory')
        names.add(row['path'])
    return expected


def open_regular(path, mode='rb', **kwargs):
    """Open only a regular file, following existing regular-file symlinks."""
    path = Path(path)
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError('Expected a regular file: ' + str(path))
    # A POSIX FIFO substituted after the preflight must not block open().
    # The opened descriptor, not merely the path, determines its actual type.
    flags = os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError('Expected a regular file: ' + str(path))
        return os.fdopen(fd, mode, **kwargs)
    except BaseException:
        os.close(fd)
        raise


def verify(jar, inventory):
    jar = Path(jar)
    expected = validate_inventory(inventory)
    # Hash and inspect the same opened object. Reopening the path can combine a
    # digest from an old candidate with members from a concurrently replaced JAR.
    with open_regular(jar) as candidate:
        identity = file_identity(os.fstat(candidate.fileno()))
        if identity[2] != inventory['artifact']['bytes']:
            raise ValueError('Complete local JAR length differs')
        if digest(candidate) != inventory['artifact']['sha256']:
            raise ValueError('Complete local JAR hash differs; a new build needs its own evidence')
        candidate.seek(0)
        with zipfile.ZipFile(candidate) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)) or set(names) != {row['path'] for row in expected}:
                raise ValueError('Complete unique member membership differs')
            for row in expected:
                if archive.getinfo(row['path']).file_size != row['bytes']:
                    raise ValueError('Member length differs: ' + row['path'])
                with archive.open(row['path']) as stream:
                    if digest(stream) != row['sha256']:
                        raise ValueError('Member hash differs: ' + row['path'])
        try:
            unchanged = (file_identity(os.fstat(candidate.fileno())) == identity
                         and file_identity(jar.stat()) == identity)
        except OSError as exc:
            raise ValueError('Candidate path changed during verification') from exc
        if not unchanged:
            raise ValueError('Candidate path or bytes changed during verification')
    return dict(passed=True, completeMembersVerified=len(expected),
                runtimeExecutionPerformed=False, completeAoAPort=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--artifact', required=True)
    parser.add_argument('--inventory', required=True)
    args = parser.parse_args()
    with open_regular(args.inventory, 'r', encoding='utf-8') as expected:
        inventory = json.load(expected)
    print(json.dumps(verify(args.artifact, inventory)))


if __name__ == '__main__':
    main()
