import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

class ProjectionTests(unittest.TestCase):
    def test_two_atomic_publications_keep_checkpoint(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); state=root/'state'; artifacts=root/'artifacts'; projection=root/'projection'
            state.mkdir(); artifacts.mkdir(); projection.mkdir()
            config=root/'config.json'; target=projection/'history.sqlite'
            config.write_text(json.dumps({'database':str(target),'state':str(state),'artifacts':str(artifacts)}))
            command=[sys.executable,'-B','project_sources.py','--config',str(config)]
            subprocess.run(command,check=True,capture_output=True,text=True)
            first=target.stat().st_ino
            (state/'synthetic-3.json').write_text(json.dumps({'repository':'synthetic/repo','issue':3,'revision':1,'state':'open'}))
            subprocess.run(command,check=True,capture_output=True,text=True)
            with sqlite3.connect(target) as db:
                self.assertTrue(db.execute("SELECT 1 FROM events WHERE project='synthetic/repo' AND issue=3").fetchone())
            self.assertNotEqual(first,target.stat().st_ino)
            self.assertTrue(target.with_name('.history.sqlite.checkpoint.sqlite').is_file())

if __name__=='__main__': unittest.main()
