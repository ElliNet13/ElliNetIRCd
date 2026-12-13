import unittest

from ellinetircd.ratelimit import FailureLimiter


class TestFailureLimiter(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 1000.0
        self.limiter = FailureLimiter(3, 60, clock=lambda: self.now)

    def test_locks_after_max_failures(self) -> None:
        for _ in range(2):
            self.limiter.fail("a")
        self.assertEqual(self.limiter.retry_after("a"), 0)
        self.limiter.fail("a")
        self.assertEqual(self.limiter.retry_after("a"), 60)
        self.assertEqual(self.limiter.retry_after("b"), 0)

    def test_lockout_ends(self) -> None:
        for _ in range(3):
            self.limiter.fail("a")
        self.now += 59
        self.assertAlmostEqual(self.limiter.retry_after("a"), 1)
        self.now += 2
        self.assertEqual(self.limiter.retry_after("a"), 0)

    def test_failures_expire(self) -> None:
        self.limiter.fail("a")
        self.limiter.fail("a")
        self.now += 61
        self.limiter.fail("a")
        self.assertEqual(self.limiter.retry_after("a"), 0)

    def test_hammering_while_locked_does_not_extend_forever(self) -> None:
        for _ in range(50):
            self.limiter.fail("a")
        self.assertEqual(self.limiter.retry_after("a"), 60)
        self.now += 61
        self.assertEqual(self.limiter.retry_after("a"), 0)

    def test_several_keys(self) -> None:
        for _ in range(3):
            self.limiter.fail("ip", "account")
        self.assertEqual(self.limiter.retry_after("other-ip", "account"), 60)
        self.limiter.clear("account")
        self.assertEqual(self.limiter.retry_after("other-ip", "account"), 0)
        self.assertEqual(self.limiter.retry_after("ip", "account"), 60)

    def test_forgets_idle_keys(self) -> None:
        self.limiter.fail("a")
        self.now += 61
        self.limiter.retry_after("a")
        self.assertNotIn("a", self.limiter._failures)
