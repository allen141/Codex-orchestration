import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

RUNNER=Path(__file__).parents[1]/'deploy'/'unraid-dashboard.sh'

class UnraidRunnerTests(unittest.TestCase):
    def test_start_is_idempotent_retries_failures_and_stops_cleanly(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); count=root/'count';ready=root/'ready';updated=root/'updated'
            worker=root/'fixture_projector.py'
            worker.write_text('''import os,time
from pathlib import Path
p=Path(os.environ["FIXTURE_COUNT"]); n=int(p.read_text())+1 if p.exists() else 1;p.write_text(str(n))
if n==1: raise SystemExit(1)
Path(os.environ["FIXTURE_READY"]).touch();time.sleep(.25)
''')
            updater=root/'update.sh';updater.write_text('#!/bin/sh\ntouch "$FIXTURE_UPDATED"\n');updater.chmod(0o755)
            config=root/'config.env';config.write_text('PROJECTOR_SCRIPT='+str(worker)+'\nPROJECTOR_CONFIG='+str(root/'projection.json')+'\nPROJECTOR_INTERVAL=0.1\nDASHBOARD_UPDATE_SCRIPT='+str(updater)+'\nFIXTURE_COUNT='+str(count)+'\nFIXTURE_READY='+str(ready)+'\nFIXTURE_UPDATED='+str(updated)+'\n')
            env=os.environ.copy();env.update(CODEX_DASHBOARD_CONFIG=str(config),CODEX_DASHBOARD_RUNTIME=str(root/'run'),CODEX_DASHBOARD_LOG=str(root/'log'))
            def run(action):return subprocess.run([str(RUNNER),action],env=env,capture_output=True,text=True)
            self.assertEqual(run('start').returncode,0)
            pidfile=root/'run/projector.pid'
            for _ in range(100):
                if ready.exists():break
                time.sleep(.05)
            self.assertTrue(ready.exists(),'projector did not recover: '+((root/'log').read_text() if (root/'log').exists() else 'no runner log'))
            pid=pidfile.read_text();self.assertEqual(run('status').returncode,0)
            self.assertEqual(run('start').returncode,0);self.assertEqual(pidfile.read_text(),pid)
            self.assertEqual(run('update-once').returncode,0);self.assertTrue(updated.exists())
            self.assertEqual(run('stop').returncode,0);self.assertEqual(run('status').returncode,1)
            n=int(count.read_text());time.sleep(.35);self.assertEqual(int(count.read_text()),n)

if __name__=='__main__':unittest.main()
