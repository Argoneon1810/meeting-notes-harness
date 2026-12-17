"""훅이 뼈대와 내용을 가르는지 임시 저장소에서 본다.

    python -B -X utf8 -m unittest discover -s .githooks/tests
"""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[1]


class Guard(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="guard-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        shutil.copytree(HOOKS, self.repo / ".githooks", ignore=shutil.ignore_patterns("tests", "__pycache__"))
        self.ok("init", "-q", "-b", "main")
        for key, value in (("user.name", "t"), ("user.email", "t@example.invalid"), ("core.autocrlf", "false"),
                           ("core.hooksPath", ".githooks")):
            self.ok("config", key, value)
        self.put("AGENTS.md", "뼈대 1\n")
        self.put("inbox/.gitkeep", "")
        self.ok("add", ".githooks", "AGENTS.md", "inbox/.gitkeep")
        self.ok("commit", "-qm", "뼈대")
        self.ok("switch", "-qc", "meetings")
        self.put("series/가/회의.md", "말\n")
        self.ok("add", "series")
        self.ok("commit", "-qm", "내용")

    def git(self, *a: str, cwd: Path | None = None) -> tuple[int, str]:
        r = subprocess.run(["git", *a], cwd=cwd or self.repo, capture_output=True)
        return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")

    def ok(self, *a: str, cwd: Path | None = None) -> str:
        code, out = self.git(*a, cwd=cwd)
        self.assertEqual(code, 0, f"{a}: {out}")
        return out.strip()

    def refused(self, *a: str, cwd: Path | None = None) -> None:
        code, out = self.git(*a, cwd=cwd)
        self.assertNotEqual(code, 0, f"막혀야 합니다: {a}: {out}")
        self.assertIn("멈춤", out)

    def put(self, name: str, text: str, root: Path | None = None) -> None:
        p = (root or self.repo) / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="\n")

    def skeleton(self) -> Path:
        tree = self.tmp / "skeleton"
        self.ok("worktree", "add", "-q", str(tree), "main")
        return tree

    def test_skeleton_moves_from_main_into_meetings(self):
        tree = self.skeleton()
        self.put("AGENTS.md", "뼈대 2\n", tree)
        self.ok("commit", "-qam", "뼈대 고침", cwd=tree)
        self.ok("merge", "-q", "--no-edit", "main")
        self.assertEqual((self.repo / "AGENTS.md").read_text(encoding="utf-8"), "뼈대 2\n")
        self.assertTrue((self.repo / "series/가/회의.md").exists())

    def test_content_cannot_be_committed_outside_meetings(self):
        tree = self.skeleton()
        for name in ("series/나/회의.md", "decisions.md", ".agents/overrides/a.md",
                     ".agents/hooks.json", "inbox/녹음.txt"):
            self.put(name, "x", tree)
            self.ok("add", "-f", name, cwd=tree)
            self.refused("commit", "-qm", "내용", cwd=tree)
            self.ok("rm", "-qf", "--cached", name, cwd=tree)

    def test_skeleton_cannot_be_committed_on_meetings(self):
        self.put("AGENTS.md", "뼈대 2\n")
        self.refused("commit", "-qam", "뼈대")
        self.put("새뼈대.md", "x")
        self.ok("checkout", "-q", "AGENTS.md")
        self.ok("add", "새뼈대.md")
        self.refused("commit", "-qm", "뼈대")

    def test_the_owner_may_look_at_any_branch_while_work_goes_on(self):
        for looking in ("main", "meetings"):
            self.ok("switch", "-q", looking)
            tree = self.tmp / f"work-{looking}"
            self.ok("worktree", "add", "-q", "-b", f"work/{looking}", str(tree), "main")
            self.put("AGENTS.md", f"뼈대 {looking}\n", tree)
            self.ok("commit", "-qam", "뼈대", cwd=tree)
            self.move(f"work/{looking}", "main")
            tree = self.tmp / f"content-{looking}"
            self.ok("worktree", "add", "-q", "-b", f"meetings-work/{looking}", str(tree), "meetings")
            self.ok("merge", "-q", "--no-edit", "main", cwd=tree)
            self.put("decisions.md", f"{looking}\n", tree)
            self.ok("add", "decisions.md", cwd=tree)
            self.ok("commit", "-qm", "대장", cwd=tree)
            self.put("AGENTS.md", "다름\n", tree)
            self.refused("commit", "-qam", "뼈대", cwd=tree)
            self.move(f"meetings-work/{looking}", "meetings")
            self.assertEqual(self.ok("branch", "--show-current"), looking)
            self.assertEqual(self.ok("status", "--porcelain"), "")
            self.assertEqual(self.ok("show", "meetings:AGENTS.md"), f"뼈대 {looking}")
        self.refused("fetch", ".", "meetings-work/meetings:main")

    def move(self, work: str, target: str) -> None:
        if self.ok("branch", "--show-current") == target:
            self.ok("merge", "-q", "--ff-only", work)
        else:
            self.ok("fetch", "-q", ".", f"{work}:{target}")

    def test_main_never_takes_the_history_of_meetings(self):
        before = self.ok("rev-parse", "main")
        self.refused("branch", "-f", "main", "meetings")
        tree = self.skeleton()
        self.refused("merge", "--ff-only", "meetings", cwd=tree)
        self.ok("reset", "-q", "--hard", "main", cwd=tree)
        self.refused("merge", "--no-ff", "-m", "머지", "meetings", cwd=tree)
        self.assertEqual(self.ok("rev-parse", "main"), before)

    def test_deleting_content_later_does_not_make_it_mergeable(self):
        self.ok("rm", "-rq", "series")
        self.ok("commit", "-qm", "지움")
        self.refused("branch", "-f", "main", "meetings")

    def test_a_conflicting_merge_can_be_finished(self):
        tree = self.skeleton()
        self.put("AGENTS.md", "뼈대 2\n", tree)
        self.ok("commit", "-qam", "뼈대 고침", cwd=tree)
        self.ok("-c", "core.hooksPath=none", "commit", "-q", "--allow-empty", "-m", "빈 것")
        self.put("AGENTS.md", "다름\n")
        self.ok("-c", "core.hooksPath=none", "commit", "-qam", "훅 없이 고친 뼈대")
        self.assertNotEqual(self.git("merge", "main")[0], 0)
        self.put("AGENTS.md", "뼈대 2\n")
        self.ok("add", "AGENTS.md")
        self.ok("commit", "-qm", "머지")

    def test_video_metadata_is_meetings_only_and_processing_is_gitignored(self):
        # 1) series/.../video/*.json은 meetings에서만 커밋 가능하고 main에서는 차단된다
        meta = "series/가/meetings/2026-12-16-lec/video/slides.raw.json"
        self.put(meta, '{"version": 1}\n')
        self.ok("add", meta)
        self.ok("commit", "-qm", "영상 메타")

        tree = self.skeleton()
        self.put(meta, '{"version": 1}\n', tree)
        self.ok("add", "-f", meta, cwd=tree)
        self.refused("commit", "-qm", "영상 메타 main 차단", cwd=tree)
        self.ok("rm", "-qf", "--cached", meta, cwd=tree)

        # 2) .gitignore에 /processing/이 있으면 처리 중 영상·프레임이 git 추적에서 제외된다
        self.put(".gitignore", "/processing/\n*.mov\n*.webm\n*.avi\n")
        self.put("processing/가__2026-12-16-lec/raw.mp4", "video")
        self.put("processing/가__2026-12-16-lec/frames/f_0001.jpg", "jpg")
        status = self.ok("status", "--short")
        self.assertNotIn("processing/", status)

    def test_only_histories_without_content_can_be_pushed(self):
        remote = self.tmp / "r.git"
        self.ok("init", "-q", "--bare", str(remote))
        self.ok("push", "-q", str(remote), "main")
        self.refused("push", "-q", str(remote), "meetings")
        self.refused("push", "-q", str(remote), "meetings:refs/heads/other")
        self.ok("tag", "-a", "v9.9.9", "-m", "t", "meetings")
        self.refused("push", "-q", str(remote), "v9.9.9")


if __name__ == "__main__":
    unittest.main()
