import tempfile
import unittest.mock
from pathlib import Path

import trio

import ellinetircd.accounts
from ellinetircd.PluginAPI import GenericContext
from ellinetircd.config import config as cfg
from ellinetircd.core_plugins.NickServ import NickServ
from ellinetircd.server import ServLocal
from ellinetircd.states import *
from .common import AsyncTestCase, TestIRC, waitfor


class TestNickServ(AsyncTestCase, TestIRC):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        # Accounts of these tests live in a database of their own
        cls._tmpdir = tempfile.TemporaryDirectory()
        cls._db_patch = unittest.mock.patch.object(
            ellinetircd.accounts, "DATABASE_PATH", Path(cls._tmpdir.name) / "accounts.db")
        cls._db_patch.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._db_patch.stop()
        cls._tmpdir.cleanup()
        super().tearDownClass()

    def setUp(self) -> None:
        super().setUp()
        # The bot of a test is not cleaned up when the test ends, do not share it with the next one
        self._servlocal = ServLocal(cfg.HOST, cfg.PASS, {}, {}, [])

    async def expect(self, user, text: str, timeout: float = 5) -> None:
        """ Wait for ``text`` to be said to ``user``, NickServ may be busy hashing passwords. """
        received = ""
        with trio.move_on_after(timeout):
            while text not in received:
                received += await user.urecv()
        self.assertIn(text, received)

    async def start_nickserv(self, nursery) -> None:
        await self.start_server(nursery)
        nursery.start_soon(NickServ.setup, GenericContext())
        self.assertTrue(await waitfor(lambda: "NickServ" in self._servlocal.users, timeout=5))
        # The bot is registered when its welcome made it through
        await waitfor(lambda: "NickServ" in self._servlocal.users
                      and type(self._servlocal.users["NickServ"].state) is RegisteredState, timeout=5)

    async def atest_register_identify(self, nursery) -> None:
        await self.start_nickserv(nursery)

        # A new account signs its owner in
        alice = await self.connect_user()
        await self.register(alice, 'nsalice')
        self.assertFalse(alice.identified)
        await alice.usend('PRIVMSG NickServ :REGISTER hunter2 alice@example.org')
        self.assertTrue(await waitfor(lambda: alice.identified, timeout=5))
        await self.expect(alice, 'Registration successful.')
        self.assertIn('r', alice.modes)
        await alice.usend('QUIT')
        await alice.waitforstate(QuitState)

        # Back with that nick, she is held in the "not signed in" state
        alice = await self.connect_user()
        await alice.usend(['NICK nsalice', 'USER alice 0 * :Alice'])
        self.assertTrue(await alice.waitforstate(UnidentifiedState))
        welcome = await alice.urecv()
        self.assertIn(' 001 nsalice ', welcome)
        self.assertIn('is registered. Sign in with /msg NickServ IDENTIFY', welcome)
        self.assertNotIn('r', alice.modes)

        # She cannot do much
        for command in ('JOIN #nsalice', 'WHO #nsalice', 'NOTICE nsalice :hi', 'MODE nsalice', 'KICK #a b'):
            await alice.usend(command)
            self.assertIn('You must sign in to your nickname first', await alice.urecv(), command)
        await alice.usend('PRIVMSG nsalice :hello me')
        self.assertIn('only NickServ can be messaged', await alice.urecv())
        self.assertIsInstance(alice.state, UnidentifiedState)
        token = 'abcd'
        await alice.usend(f'PING {token}')
        self.assertEqual(await alice.urecv(), f':ip6-localhost PONG ip6-localhost {token}\r\n')

        # A wrong password does not help
        await alice.usend('PRIVMSG NickServ :IDENTIFY nope')
        await self.expect(alice, 'Incorrect password.')
        self.assertIsInstance(alice.state, UnidentifiedState)

        # The right one does
        await alice.usend('PRIVMSG NickServ :IDENTIFY hunter2')
        self.assertTrue(await alice.waitforstate(RegisteredState) or await waitfor(lambda: type(alice.state) is RegisteredState, timeout=5))
        await self.expect(alice, 'Login successful.')
        self.assertIn('r', alice.modes)
        await alice.usend('JOIN #nsalice')
        self.assertIn('JOIN #nsalice', await alice.urecv())

    async def atest_changing_nick(self, nursery) -> None:
        await self.start_nickserv(nursery)

        owner = await self.connect_user()
        await self.register(owner, 'nsowner')
        await owner.usend('PRIVMSG NickServ :REGISTER pw')
        await self.expect(owner, 'Registration successful.')
        self.assertTrue(owner.identified)
        await owner.usend('QUIT')
        await owner.waitforstate(QuitState)

        bob = await self.connect_user()
        await self.register(bob, 'nsbob')
        await bob.usend('JOIN #nsswitch')
        await bob.urecv()

        # Taking a registered nick locks bob until he gets rid of it
        await bob.usend('NICK nsowner')
        self.assertTrue(await waitfor(lambda: type(bob.state) is UnidentifiedState))
        self.assertIn(':nsbob!~nsbob@::1 NICK nsowner\r\n', await bob.urecv())
        await bob.usend('PRIVMSG #nsswitch :hello')
        self.assertIn('only NickServ can be messaged', await bob.urecv())

        await bob.usend('NICK nsbob2')
        self.assertTrue(await waitfor(lambda: type(bob.state) is RegisteredState))
        await bob.urecv()
        await bob.usend('PRIVMSG #nsswitch :hello')
        self.assertEqual(await bob.urecv(), '')

    async def atest_ghost(self, nursery) -> None:
        await self.start_nickserv(nursery)

        owner = await self.connect_user()
        await self.register(owner, 'nsghost')
        await owner.usend('PRIVMSG NickServ :REGISTER secret')
        await self.expect(owner, 'Registration successful.')
        self.assertTrue(owner.identified)
        await owner.usend('QUIT')
        await owner.waitforstate(QuitState)

        # Somebody takes the nick, and stays on it
        thief = await self.connect_user()
        await thief.usend(['NICK nsghost', 'USER thief 0 * :Thief'])
        self.assertTrue(await thief.waitforstate(UnidentifiedState))
        await thief.urecv()

        # The owner has to use another nick, and cannot get the one he wants
        owner = await self.connect_user()
        await self.register(owner, 'nsguest')
        await owner.usend('NICK nsghost')
        self.assertIn('433', await owner.urecv())

        await owner.usend('PRIVMSG NickServ :GHOST nsghost')
        await self.expect(owner, 'Usage: /msg NickServ GHOST <nickname> <password>')
        await owner.usend('PRIVMSG NickServ :GHOST nsghost wrong')
        await self.expect(owner, 'Incorrect password.')
        self.assertIsInstance(thief.state, UnidentifiedState)
        await owner.usend('PRIVMSG NickServ :GHOST nobody-here secret')
        await self.expect(owner, 'nobody-here is not a registered nickname.')
        await owner.usend('PRIVMSG NickServ :GHOST nsguest secret')
        await self.expect(owner, 'nsguest is not a registered nickname.')

        # With the password, the squatter is gone and the nick is free
        await owner.usend('PRIVMSG NickServ :GHOST nsghost secret')
        self.assertTrue(await thief.waitforstate(QuitState) or await waitfor(lambda: type(thief.state) is QuitState, timeout=5))
        await self.expect(owner, 'nsghost has been ghosted')
        self.assertNotIn('nsghost', self._servlocal.users)

        # ...which the owner can take, and sign in to
        await owner.usend('NICK nsghost')
        self.assertTrue(await waitfor(lambda: type(owner.state) is UnidentifiedState))
        await owner.usend('PRIVMSG NickServ :IDENTIFY secret')
        await self.expect(owner, 'Login successful.')
        self.assertIsInstance(owner.state, RegisteredState)

        # Nobody can ghost himself
        await owner.usend('PRIVMSG NickServ :GHOST nsghost secret')
        await self.expect(owner, "You can't ghost yourself.")

    async def atest_brute_force_lockout(self, nursery) -> None:
        await self.start_nickserv(nursery)

        owner = await self.connect_user()
        await self.register(owner, 'nsbrute')
        await owner.usend('PRIVMSG NickServ :REGISTER rightpw')
        await self.expect(owner, 'Registration successful.')
        await owner.usend('QUIT')
        await owner.waitforstate(QuitState)

        attacker = await self.connect_user()
        await attacker.usend(['NICK nsbrute', 'USER x 0 * :x'])
        self.assertTrue(await attacker.waitforstate(UnidentifiedState))
        await attacker.urecv()

        for i in range(cfg.AUTH_MAX_FAILURES):
            await attacker.usend(f'PRIVMSG NickServ :IDENTIFY wrong{i}')
            await self.expect(attacker, 'Incorrect password.')

        # Even the right password is not looked at anymore, whatever the command
        await attacker.usend('PRIVMSG NickServ :IDENTIFY rightpw')
        await self.expect(attacker, 'Too many wrong passwords, try again in')
        self.assertIsInstance(attacker.state, UnidentifiedState)
        other = await self.connect_user()
        await self.register(other, 'nsbrute2')
        await other.usend('PRIVMSG NickServ :GHOST nsbrute rightpw')
        await self.expect(other, 'Too many wrong passwords, try again in')
        self.assertIn('nsbrute', self._servlocal.users)
