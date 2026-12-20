import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SHA='a'*40
DIGEST='sha256:'+'b'*64
OLD='ghcr.io/test/codex-dashboard@sha256:'+'c'*64
SCRIPT=Path(__file__).parents[1]/'deploy'/'update.sh'

class DeployTests(unittest.TestCase):
    def run_update(self, no_old=False, fail_new=False, fail_health=0):
        t=tempfile.TemporaryDirectory(); root=Path(t.name); binp=root/'bin';binp.mkdir(); project=root/'project';project.mkdir()
        token=root/'token';token.write_text('synthetic-token')
        (binp/'jq').write_text("""#!/bin/sh
FILTER="$*"; DATA=$(cat)
case "$FILTER" in *workflow_runs*) echo '{"id":42,"head_sha":"__SHA__"}' ;; *.id*) case "$DATA" in *head_sha*) echo 42 ;; *) echo 7 ;; esac ;; *head_sha*) echo "__SHA__" ;; *artifacts*) echo '{"id":7}' ;; *dashboard-image*) echo true ;; *) echo 7 ;; esac
""".replace('__SHA__',SHA))
        (binp/'curl').write_text("""#!/bin/sh
for arg do URL="$arg"; done
case "$URL" in *"/actions/runs?"*) echo '{"workflow_runs":[{"id":42,"head_sha":"__SHA__","head_branch":"main","conclusion":"success","path":".github/workflows/dashboard.yml","run_number":1}]}' ;; *"/jobs?"*) echo '{"jobs":[{"name":"dashboard-image","conclusion":"success"}]}' ;; *"/artifacts?"*) echo '{"artifacts":[{"id":7,"name":"dashboard-image-digest","expired":false}]}' ;; *"/artifacts/7/zip"*) exit 0 ;; *health*) n=0; test -f "$MOCK_COUNT" && n=$(cat "$MOCK_COUNT"); n=$((n+1)); echo "$n" > "$MOCK_COUNT"; test "$n" -le "$MOCK_FAIL_HEALTH" && exit 22 || exit 0 ;; *) exit 2 ;; esac
""".replace('__SHA__',SHA))
        (binp/'unzip').write_text('#!/bin/sh\necho '+DIGEST+'\n')
        (binp/'sleep').write_text('#!/bin/sh\nexit 0\n')
        (binp/'docker').write_text('''#!/bin/sh
echo "$*|${DASHBOARD_IMAGE:-}" >> "$MOCK_LOG"
case "$*" in *"compose -f"*"ps -q"*) [ "$MOCK_NO_OLD" = 1 ] || echo c1 ;; *"inspect --format"*) echo '''+OLD+''' ;; *"compose -f"*"up -d"*) [ "$MOCK_FAIL_NEW" != 1 ] || [ "${DASHBOARD_IMAGE:-}" = '''+OLD+''' ] ;; esac
exit $?
''')
        for f in binp.iterdir(): f.chmod(0o755)
        env=os.environ.copy();env.update(PATH=str(binp)+os.pathsep+env['PATH'],GITHUB_REPOSITORY='test/repo',GITHUB_TOKEN_FILE=str(token),COMPOSE_PROJECT_DIR=str(project),COMPOSE_FILE='compose.yaml',SERVICE_NAME='dashboard',HEALTH_URL='http://private/health',IMAGE='ghcr.io/test/codex-dashboard',MOCK_LOG=str(root/'log'),MOCK_COUNT=str(root/'count'),MOCK_FAIL_HEALTH=str(fail_health),MOCK_NO_OLD='1' if no_old else '0',MOCK_FAIL_NEW='1' if fail_new else '0')
        result=subprocess.run([str(SCRIPT)],env=env,capture_output=True,text=True)
        log=(root/'log').read_text() if (root/'log').exists() else ''
        t.cleanup();return result,log

    def test_deploy_uses_immutable_digest(self):
        result,log=self.run_update();self.assertEqual(result.returncode,0,result.stderr+result.stdout);self.assertIn('ghcr.io/test/codex-dashboard@'+DIGEST,log)

    def test_health_failure_restores_previous_compose_reference(self):
        result,log=self.run_update(fail_health=12);self.assertNotEqual(result.returncode,0);self.assertIn('ghcr.io/test/codex-dashboard@'+DIGEST,log);self.assertIn(OLD,log)

    def test_first_deployment_failure_removes_broken_service(self):
        result,log=self.run_update(no_old=True,fail_new=True);self.assertNotEqual(result.returncode,0);self.assertIn('compose -f compose.yaml rm -sf dashboard',log)

if __name__=='__main__':unittest.main()
