"""Build a sanitized D01 SQLite projection on the trusted host, outside the service."""
import argparse
import json
import os
import sqlite3
import tempfile
from pathlib import Path
from history.collector import connect, reconcile

parser = argparse.ArgumentParser()
parser.add_argument('--config', required=True)
args = argparse.Namespace(**json.loads(Path(parser.parse_args().config).read_text()))
for key in ('home', 'docker_home', 'github'):
    setattr(args, key, getattr(args, key, []))
target = Path(args.database)
target.parent.mkdir(parents=True, exist_ok=True)
checkpoint = target.with_name('.' + target.name + '.checkpoint.sqlite')
db = connect(checkpoint)
try:
    errors = reconcile(db, args.state, args.artifacts, args.home, args.docker_home, args.github)
    if errors:
        raise RuntimeError('source errors; keeping previous published projection')
    fd, temporary = tempfile.mkstemp(prefix='.projection-', suffix='.sqlite', dir=str(target.parent))
    os.close(fd)
    try:
        output = sqlite3.connect(temporary)
        db.backup(output)
        output.close()
        os.chmod(temporary, 0o444)
        os.replace(temporary, target)
    except Exception:
        try: os.unlink(temporary)
        except OSError: pass
        raise
    print('sanitized projection published')
finally:
    db.close()
