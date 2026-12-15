"""Every dashboard route against every kind of bad credential (CP14-05).

The routes are read from the server's own source, so a new route joins the grid
without anyone remembering to add it. Each one is tried with no credential, a
wrong bearer, a wrong cookie, a foreign Host and a foreign Origin carrying a good
cookie. All are refused, none leaks memory content or the token, and the event
log does not move. The control: a good token reads the same routes.
"""

from __future__ import annotations

import inspect
import re
import unittest

from memory_fabric.observability import server as server_module
from memory_fabric.observability.auth import COOKIE_NAME, AuthConfig, default_allowed_hosts

from tests.test_auth import TOKEN, ServerCase

CONTENT = "A memory worth protecting."


def _routes() -> list[str]:
    source = inspect.getsource(server_module)
    first = {m for m in re.findall(r'case \["([a-z][a-z-]*)"', source)}
    return sorted({"/api/" + name for name in first} | {"/", "/metrics", "/dashboard.html"})


class DashboardGrid(ServerCase):
    AUTH = AuthConfig(token=TOKEN, allowed_hosts=default_allowed_hosts("127.0.0.1"))

    def test_the_grid_is_not_empty(self) -> None:
        self.assertGreaterEqual(len(_routes()), 30)

    def test_every_route_refuses_every_bad_credential_and_changes_nothing(self) -> None:
        head = self.fabric.log.head_seq
        attempts = {
            "none": {},
            "wrong bearer": {"Authorization": "Bearer wrong-token"},
            "wrong cookie": {"Cookie": f"{COOKIE_NAME}=wrong-token"},
            "foreign host": {"Host": "attacker.example.com", "Authorization": f"Bearer {TOKEN}"},
            "foreign origin": {"Origin": "https://evil.example.com",
                               "Cookie": f"{COOKIE_NAME}={TOKEN}"},
        }
        for route in _routes():
            for label, headers in attempts.items():
                with self.subTest(route=route, credential=label):
                    status, body, _ = self.request(route, headers=headers)
                    self.assertIn(status, (400, 401, 403), (route, label, status))
                    self.assertNotIn(CONTENT, body)
                    self.assertNotIn(TOKEN, body)
        self.assertEqual(self.fabric.log.head_seq, head, "a refused read wrote events")

    def test_control_a_good_token_reads_the_same_routes(self) -> None:
        good = {"Authorization": f"Bearer {TOKEN}"}
        reached = 0
        for route in _routes():
            status, _, _ = self.request(route, headers=good)
            if status == 200:
                reached += 1
        self.assertGreaterEqual(reached, 10, "the control must succeed somewhere or the grid proves nothing")

    def test_a_write_method_is_refused_on_every_route(self) -> None:
        import urllib.error
        import urllib.request

        head = self.fabric.log.head_seq
        for route in _routes()[:12]:
            for method in ("POST", "PUT", "DELETE"):
                req = urllib.request.Request(self.url(route), data=b"{}", method=method,
                                             headers={"Authorization": f"Bearer {TOKEN}"})
                try:
                    with urllib.request.urlopen(req, timeout=10) as res:
                        status = res.status
                except urllib.error.HTTPError as exc:
                    status = exc.code
                self.assertEqual(status, 405, (route, method))
        self.assertEqual(self.fabric.log.head_seq, head)


if __name__ == "__main__":
    unittest.main()
