"""Check the registration and dependency order that drive dashboard dispatch."""

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REGISTRY = json.loads((ROOT / "projects.json").read_text(encoding="utf-8"))
REPOSITORY = "allen141/Codex-orchestration"


class DashboardRegistration(unittest.TestCase):
    def setUp(self):
        projects = REGISTRY["projects"]
        for field in ("id", "repository", "path"):
            values = [p[field].casefold() for p in projects]
            self.assertEqual(len(values), len(set(values)), f"Duplicate {field}")
        self.project = next(p for p in projects if p["repository"] == REPOSITORY)

    def test_delivery_gates(self):
        project = self.project
        self.assertEqual(project["default_branch"], "main")
        self.assertEqual(project["ready_label"], "ready")
        self.assertEqual(project["merge_owner"], "orchestrator")
        self.assertIn("dashboard-tests", project["required_checks"])
        self.assertTrue(project["review_required"])
        self.assertEqual(project["review_policy"]["reviewer"], "independent Codex worker")
        self.assertTrue(project["review_policy"]["invalidate_on_new_commit"])
        self.assertTrue(
            any(
                "dashboard-tests" in check and "merged main" in check
                for check in project["post_merge_checks"]
            ),
            "Require dashboard-tests on the merged main commit",
        )

    def test_worker_execution(self):
        execution = REGISTRY["execution"]
        if execution["mode"] == "docker":
            self.assertTrue(Path(execution["worker_launcher"]).is_absolute())
            self.assertTrue(Path(execution["worktree_root"]).is_absolute())
            return

        self.assertEqual(execution["mode"], "codex_app")
        self.assertIs(execution["archive_after_verified_merge"], True)
        # Live host and checkout matching is checked separately before dispatch.
        bindings = set()
        for project in REGISTRY["projects"]:
            if not project["dispatch_enabled"]:
                continue
            with self.subTest(project=project["id"]):
                binding = []
                for key in ("codex_app_host_id", "codex_app_project_id"):
                    value = project.get(key)
                    self.assertIsInstance(value, str, f"Missing {key} for {project['id']}")
                    self.assertTrue(value.strip(), f"Empty {key} for {project['id']}")
                    binding.append(value.strip())
                self.assertNotIn(tuple(binding), bindings, "Duplicate App project binding")
                bindings.add(tuple(binding))

    def test_subscription_limits(self):
        defaults = REGISTRY["defaults"]
        self.assertEqual(self.project["max_workers"], 2)
        self.assertEqual(defaults["max_workers"], 2)
        self.assertGreaterEqual(defaults["reserve_percent"], 30)
        self.assertFalse(defaults["paid_fallback"])

    def test_worker_model_trial(self):
        trial = REGISTRY["defaults"]["worker_model_trial"]
        self.assertEqual(trial["speed"], "standard")
        self.assertEqual(trial["apply_on"], ["dispatch", "resume"])
        self.assertEqual(trial["default_implementation"], "implementation")
        self.assertEqual(trial["review"], "independent_review")
        models = REGISTRY["models"]
        for role in (trial["default_implementation"], trial["review"], "bounded_implementation",
                     "visual_implementation", "detailed_visual_implementation", "complex_implementation"):
            with self.subTest(role=role):
                self.assertEqual(models[role], dict(model="gpt-6.2-sol", reasoning_effort="high"))
        for role, model, effort in [
            ("mechanical_implementation", "gpt-6-luna", "medium"),
            ("simple_implementation", "gpt-6-luna", "high"),
            ("status_reporting", "gpt-6-luna", "low"),
            ("difficult_debugging", "gpt-6.2-sol", "xhigh"),
        ]:
            with self.subTest(role=role):
                self.assertEqual(models[role], dict(model=model, reasoning_effort=effort))

    def test_targeted_recheck_preserves_pilot_limit(self):
        policy = REGISTRY["review_repairs"]["recheck"]
        self.assertEqual(policy["repair_scope"], "targeted")
        self.assertCountEqual(policy["full_review_triggers"],
                              ["substantial_architecture_change", "new_functionality"])
        self.assertTrue(policy["require_current_head_verdict"])
        self.assertTrue(policy["reuse_valid_evidence"])
        release = REGISTRY["dashboard_release"]
        self.assertEqual(release["review_repair_limit"], 3)
        self.assertEqual(release["max_workers"], 1)
        self.assertEqual(release["repository"], REPOSITORY)
        self.assertEqual(set(release["issues"]), set(map(str, range(30,39))))
        self.assertEqual([p["repository"] for p in REGISTRY["projects"] if p["dispatch_enabled"]], [REPOSITORY])
        self.assertEqual(REGISTRY["phase_one"]["status"], "superseded")

    def test_owner_access_blocks_release_without_stalling_development(self):
        queue = REGISTRY["dashboard_release"]["issues"]
        verified = {30, 31, 32}
        for issue in range(34, 38):
            self.assertTrue(set(queue[str(issue)]["depends_on"]) <= verified)
            verified.add(issue)
        self.assertEqual(set(queue["38"]["depends_on"]) - verified, {33})

    def test_review_repair_schedule(self):
        policy = REGISTRY["review_repairs"]
        self.assertEqual(policy["target_routine_passes"], 1)
        self.assertIs(policy["reuse_independent_reviewer"], True)
        self.assertEqual(policy["fix_passes"], [
            ["high", "medium", "low"],
            ["high", "medium"],
            ["high"],
        ])
        self.assertEqual(policy["pause_and_escalate_after_last_pass"], ["high"])
        self.assertIs(policy["open_issue_per_unfixed_finding"], True)

    def test_dashboard_scope(self):
        dashboard = self.project["dashboard"]
        spec = (ROOT / dashboard["spec"]).read_text(encoding="utf-8")
        revision = f"revision {dashboard['revision']}"
        self.assertIn(revision, spec.lower())
        override = REGISTRY.get("priority_override", "").lower()
        if "dashboard" in override:
            self.assertIn(revision, override)
        issues = dashboard["issues"]
        self.assertEqual(set(issues), {f"D{i:02}" for i in range(1, 8)})
        numbers = {issue["number"] for issue in issues.values()}
        self.assertEqual(len(numbers), len(issues))
        for key, issue in issues.items():
            with self.subTest(issue=key):
                self.assertIn(f"## {key} ", spec)
                link = f"https://github.com/{REPOSITORY}/issues/{issue['number']}"
                section = spec.split(f"## {key} ", 1)[1].split("\n## ", 1)[0]
                self.assertIn(f"]({link})", section.splitlines()[0])
                for dep, entry in issues.items():
                    linked = f"[{dep}](https://github.com/{REPOSITORY}/issues/{entry['number']})"
                    self.assertEqual(linked in section, entry["number"] in issue["depends_on"])
                self.assertTrue(set(issue["depends_on"]) <= numbers)
        self.assertEqual([k for k, v in issues.items() if not v["depends_on"]], ["D01"])

        # Resolve the graph without relying on the order of keys in projects.json.
        done = set()
        while done != numbers:
            available = {
                item["number"] for item in issues.values()
                if set(item["depends_on"]) <= done
            } - done
            self.assertTrue(available, f"Cyclic dependencies among {numbers - done}")
            done.update(available)
