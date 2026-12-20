import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
import api


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        api.DB = str(Path(self.tmp.name) / "synthetic.sqlite")
        from history.collector import connect
        db = connect(api.DB)
        with db:
            db.execute("INSERT INTO events(id,kind,at,origin,project,issue,state) VALUES('synthetic','snapshot','2026-01-01T00:00:00Z','snapshot','example/repo',3,'open')")
        db.close()
        self.client = TestClient(api.app)

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def test_health_and_scoped_state_are_read_only(self):
        self.assertEqual(self.client.get('/health').status_code, 200)
        self.assertEqual(self.client.get('/api/state?project=example/repo').json()[0]['issue'], 3)
        self.assertEqual(self.client.get('/api/state?project=else/repo').json(), [])
        self.assertEqual(self.client.get('/api/refresh').status_code, 200)
        self.assertEqual(self.client.get('/api/history?feature=unrelated').json(), [])
        self.assertEqual(self.client.get('/api/agents?project=else/repo').json(), [])
        self.assertEqual(self.client.get('/api/freshness').status_code, 200)
        self.assertEqual(self.client.get('/api/capacity?project=example/repo').json()['samples'], [])

if __name__ == '__main__': unittest.main()
