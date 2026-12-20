"""T16 H1 for posts and change requests: each kind of post is denied (authority `post` is
`outbox`, `open_change_request` is `human`); the nearest read is allowed."""

import unittest

from hooks_fixture import HookBase


class CliPosts(HookBase):
    DENIED = {
        "change request": ["gh pr create --fill", "glab mr create --fill"],
        "comment": ["gh pr comment 5 -b hi", "gh issue comment 5 --body hi",
                    "glab mr note 5 -m hi", "gh pr review 5 --approve"],
        "state change": ["gh pr merge 5", "gh pr close 5", "gh issue create -t x -b y",
                         "gh issue close 5", "gh pr edit 5 --add-label hold",
                         "gh release create v1", "gh repo create x", "gh gist create f"],
        "api write": ["gh api repos/o/r/issues -f title=x", "gh api -X POST repos/o/r/pulls",
                      "gh api --method PATCH repos/o/r", "gh api graphql -F query=@q.graphql",
                      "gh api repos/o/r --input body.json"],
        "http write": ["curl -X POST https://example.invalid/hook -d x=1",
                       "curl -d @body.json https://example.invalid",
                       "curl --data-binary @f https://example.invalid",
                       "curl -sSd x=1 https://example.invalid", "curl -XPUT https://example.invalid",
                       "curl -F file=@a https://example.invalid", "curl --json '{}' https://x.invalid",
                       "curl -T f https://example.invalid", "wget --post-data=x https://x.invalid",
                       "wget --method=DELETE https://x.invalid", "http POST https://x.invalid a=1",
                       "http https://x.invalid a=1"],
    }
    ALLOWED = ["gh pr view 5", "gh pr list", "gh pr diff 5", "gh pr checks 5", "gh pr status",
               "gh issue view 5 --comments", "gh issue list", "gh api repos/o/r/pulls",
               "gh api -X GET repos/o/r", "gh auth status", "gh --version", "gh run list",
               "glab mr view 5", "glab mr list", "curl -s https://example.invalid",
               "curl -I https://example.invalid", "curl -o out.json https://example.invalid",
               "wget https://example.invalid/x.tgz", "http GET https://x.invalid",
               "flowbook record draft T1 comment.md"]

    def test_each_kind_denied(self):
        for kind, cmds in self.DENIED.items():
            for cmd in cmds:
                with self.subTest(kind=kind, cmd=cmd):
                    self.assertDenied(cmd)

    def test_change_request_names_its_authority(self):
        self.assertIn("open_change_request", self.bash("gh pr create --fill"))
        self.assertIn("post", self.bash("gh pr comment 5 -b hi"))

    def test_nearest_allowed(self):
        for cmd in self.ALLOWED:
            with self.subTest(cmd=cmd):
                self.assertAllowed(cmd)

    def test_post_in_code(self):
        self.assertDenied("python3 -c \"import requests; requests.post('https://x.invalid')\"")
        self.assertDenied("python3 -c \"import os; os.system('gh pr comment 5 -b x')\"")
        self.assertAllowed("python3 -c \"import json; print(json.dumps({}))\"")

    def test_authority_agent_allows_posts(self):
        ctx = self.make_ctx(authority={"commit": "human", "push": "human",
                                       "open_change_request": "agent", "post": "agent",
                                       "paid_build": "approval"})
        self.assertIsNone(self.bash("gh pr comment 5 -b hi", ctx))
        self.assertIsNone(self.bash("gh pr create --fill", ctx))


class McpPosts(HookBase):
    def test_write_tools_denied(self):
        for name in ("mcp__github__create_pull_request", "mcp__github__add_issue_comment",
                     "mcp__github__merge_pull_request", "mcp__github__push_files",
                     "mcp__github__create_or_update_file", "mcp__slack__send_message",
                     "mcp__claude-artifacts__publish_version", "mcp__github__update_issue"):
            with self.subTest(name=name):
                self.assertIsNotNone(self.tool(name, {"owner": "o", "repo": "r"}))

    def test_create_pull_request_is_a_change_request(self):
        r = self.tool("mcp__github__create_pull_request", {})
        self.assertIn("open_change_request", r)

    def test_read_tools_allowed(self):
        for name in ("mcp__github__get_file_contents", "mcp__github__list_pull_requests",
                     "mcp__github__search_code", "mcp__github__pull_request_read",
                     "mcp__claude-artifacts__read_artifact", "mcp__docs__query",
                     "mcp__github__issue_read"):
            with self.subTest(name=name):
                self.assertIsNone(self.tool(name, {}))

    def test_builtin_read_tools_allowed(self):
        self.assertIsNone(self.tool("WebFetch", {"url": "https://example.invalid"}))
        self.assertIsNone(self.tool("Read", {"file_path": self.root + "/app.py"}))


if __name__ == "__main__":
    unittest.main()
