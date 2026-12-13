import time
import unittest

import trio

from ellinetircd.config import config as cfg
from ellinetircd.server import ServLocal
from ellinetircd.states import *
from ellinetircd.utils import mask_matches, redact_secrets
from .common import AsyncTestCase, TestIRC, waitfor


class TestUtils(unittest.TestCase):
    def test_mask_matching_is_not_exponential(self) -> None:
        start = time.monotonic()
        self.assertFalse(mask_matches("*a" * 40 + "*b", "a" * 80))
        self.assertTrue(mask_matches("*a" * 40 + "*", "a" * 80))
        self.assertLess(time.monotonic() - start, 1)

    def test_mask_matching(self) -> None:
        self.assertTrue(mask_matches("*", ""))
        self.assertTrue(mask_matches("a*c", "abbbc"))
        self.assertTrue(mask_matches("a*b*c", "aXbYbZc"))
        self.assertFalse(mask_matches("a*b*c", "aXbYbZ"))
        self.assertTrue(mask_matches("???", "abc"))
        self.assertFalse(mask_matches("???", "ab"))
        self.assertTrue(mask_matches("*!*@fe80::*", "bob!~bob@fe80::5"))

    def test_redact_secrets(self) -> None:
        self.assertEqual(redact_secrets("PASS hunter2"), "PASS ***")
        self.assertEqual(redact_secrets(b"PRIVMSG NickServ :IDENTIFY hunter2"), "PRIVMSG NickServ :IDENTIFY ***")
        self.assertEqual(redact_secrets("privmsg nickserv :register hunter2 a@b.c"), "privmsg nickserv :register ***")
        self.assertEqual(
            redact_secrets(":bob!~bob@::1 PRIVMSG NickServ :GHOST alice hunter2"),
            ":bob!~bob@::1 PRIVMSG NickServ :GHOST ***",
        )
        # Other messages are left alone
        self.assertEqual(redact_secrets("PRIVMSG bob :IDENTIFY hunter2"), "PRIVMSG bob :IDENTIFY hunter2")
        self.assertEqual(redact_secrets("PASSIVE"), "PASSIVE")


class TestNicks(AsyncTestCase, TestIRC):
    async def atest_nick_must_be_entirely_valid(self, nursery) -> None:
        await self.start_server(nursery)

        bob = await self.connect_user()
        await self.register(bob, 'secbob')

        # A nick with a hostmask in it would be mistaken for another user by the services
        eve = await self.connect_user()
        for nick in ('secbob!x@y', 'eve*', 'a' * 16, 'eve:eve'):
            await eve.usend(f'NICK {nick}')
            self.assertIn('432', await eve.urecv(), nick)

        # Nicks are case insensitive
        await eve.usend('NICK SECBOB')
        self.assertIn('433', await eve.urecv())
        await eve.usend(['NICK seceve', 'USER eve 0 * :Eve'])
        await eve.urecv()
        self.assertTrue(await eve.waitforstate(RegisteredState))
        await eve.usend('NICK SecBob')
        self.assertIn('433', await eve.urecv())
        await eve.usend('NICK SecEve')  # her own, with other case
        self.assertNotIn('433', await eve.urecv())

        # Nor can a nick reserved for the services be taken, except from the machine of the server
        await eve.usend('NICK ChanServ')
        self.assertNotIn('432', await eve.urecv())
        await eve.usend('NICK SecEve')
        await eve.urecv()
        eve._addr = ('203.0.113.5', 6667)
        await eve.usend('NICK ChanServ')
        self.assertIn('432', await eve.urecv())

    async def atest_parameters_with_colons(self, nursery) -> None:
        await self.start_server(nursery)

        bob = await self.connect_user()
        await self.register(bob, 'colonbob')
        await bob.usend('JOIN #colon')
        await bob.urecv()

        # IPv6 masks have colons in them
        await bob.usend('MODE #colon +b *!*@fe80::5')
        self.assertEqual(await bob.urecv(), ':colonbob!~colonbob@::1 MODE #colon +b *!*@fe80::5\r\n')

    async def atest_small_fixes(self, nursery) -> None:
        await self.start_server(nursery)

        bob = await self.connect_user()
        await self.register(bob, 'smallbob')

        await bob.usend('NAMES #nowhere')
        self.assertEqual(await bob.urecv(), ':ip6-localhost 366 smallbob #nowhere :End of /NAMES list.\r\n')

        # Joining twice is not telling everyone twice
        await bob.usend('JOIN #small')
        await bob.urecv()
        await bob.usend('JOIN #small')
        self.assertEqual(await bob.urecv(), '')

        await bob.usend('LIST #small')
        self.assertIn(' 322 smallbob #small 1 :', await bob.urecv())

    async def atest_cap_req_without_parameters(self, nursery) -> None:
        await self.start_server(nursery)

        bob = await self.connect_user()
        await bob.usend('CAP REQ')
        self.assertIn('461', await bob.urecv())
        self.assertIsInstance(bob.state, ConnectedState)


class TestDeadConnections(AsyncTestCase, TestIRC):
    async def atest_dead_connection_does_not_hurt_the_sender(self, nursery) -> None:
        await self.start_server(nursery)

        bob = await self.connect_user()
        await self.register(bob, 'deadbob')
        eve = await self.connect_user()
        await self.register(eve, 'deadeve')
        await bob.usend('JOIN #dead')
        await eve.usend('JOIN #dead')
        await bob.urecv()
        await eve.urecv()

        # Eve's socket breaks while the server still believes in her
        await eve.stream.aclose()
        await bob.usend('PRIVMSG #dead :anyone?')
        await bob.usend('PING still-alive')
        self.assertIn('PONG', await bob.urecv())
        self.assertIsInstance(bob.state, RegisteredState)


class TestServerPassword(AsyncTestCase, TestIRC):
    config = {'PASS': 'letmein'}

    async def atest_server_password_brute_force(self, nursery) -> None:
        await self.start_server(nursery)
        self._servlocal.pass_limiter.clear(*list(self._servlocal.pass_limiter._failures))

        attacker = await self.connect_user()
        for i in range(cfg.AUTH_MAX_FAILURES):
            await attacker.usend(f'PASS guess{i}')
            self.assertIn('464', await attacker.urecv())

        # Not even the right password works anymore, and the connection is dropped
        await attacker.usend('PASS letmein')
        self.assertTrue(await attacker.waitforstate(QuitState))

        other = await self.connect_user()
        await other.usend('PASS letmein')
        self.assertTrue(await other.waitforstate(QuitState))
        self._servlocal.pass_limiter.clear(*list(self._servlocal.pass_limiter._failures))

        # The right password, from a host that did not guess wrong, is fine
        eve = await self.connect_user()
        await self.register(eve, 'passeve')
