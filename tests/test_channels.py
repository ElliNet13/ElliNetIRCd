import unittest

from ellinetircd.states import *
from ellinetircd.utils import mask_matches, normalize_mask
from .common import AsyncTestCase, TestIRC, waitfor


class TestMasks(unittest.TestCase):
    def test_normalize_mask(self) -> None:
        self.assertEqual(normalize_mask("bob"), "bob!*@*")
        self.assertEqual(normalize_mask("bob!~bob"), "bob!~bob@*")
        self.assertEqual(normalize_mask("*@1.2.3.4"), "*!*@1.2.3.4")
        self.assertEqual(normalize_mask("bob!~bob@1.2.3.4"), "bob!~bob@1.2.3.4")

    def test_mask_matches(self) -> None:
        self.assertTrue(mask_matches("*!*@*", "bob!~bob@::1"))
        self.assertTrue(mask_matches("BOB!*@*", "bob!~bob@::1"))
        self.assertTrue(mask_matches("b?b!*@::1", "bob!~bob@::1"))
        self.assertTrue(mask_matches("*!~bob@*", "bob!~bob@::1"))
        self.assertFalse(mask_matches("bob!*@*", "bobby!~bobby@::1"))
        self.assertFalse(mask_matches("*!*@10.0.0.*", "bob!~bob@::1"))
        # regex characters in a mask are plain characters
        self.assertFalse(mask_matches("b.b!*@*", "bob!~bob@::1"))


class TestKick(AsyncTestCase, TestIRC):
    async def atest_kick(self, nursery) -> None:
        await self.start_server(nursery)

        bob = await self.connect_user()
        await self.register(bob, 'kickbob')
        eve = await self.connect_user()
        await self.register(eve, 'kickeve')
        liz = await self.connect_user()
        await self.register(liz, 'kickliz')

        await bob.usend('JOIN #kick')
        await bob.urecv()
        await eve.usend('JOIN #kick')
        await eve.urecv()
        await bob.urecv()

        # The creator of the channel is operator, and NAMES says so
        await bob.usend('NAMES #kick')
        self.assertIn(':@kickbob kickeve\r\n', await bob.urecv())

        # Only operators can kick
        await eve.usend('KICK #kick kickbob :mutiny')
        self.assertEqual(await eve.urecv(), ":ip6-localhost 482 kickeve #kick :You're not channel operator\r\n")
        await liz.usend('KICK #kick kickbob')
        self.assertEqual(await liz.urecv(), ":ip6-localhost 442 #kick :You're not on that channel\r\n")
        await bob.usend('KICK #nowhere kickeve')
        self.assertEqual(await bob.urecv(), ":ip6-localhost 403 #nowhere :No such channel\r\n")
        await bob.usend('KICK #kick kickliz')
        self.assertEqual(await bob.urecv(), ":ip6-localhost 441 kickbob kickliz #kick :They aren't on that channel\r\n")

        # Everyone, including the victim, sees the kick
        await bob.usend('KICK #kick kickeve :Be nice')
        line = ':kickbob!~kickbob@::1 KICK #kick kickeve :Be nice\r\n'
        self.assertEqual(await bob.urecv(), line)
        self.assertEqual(await eve.urecv(), line)

        chan = self._servlocal.channels['#kick']
        self.assertNotIn(eve, chan.users)
        self.assertNotIn(chan, eve.channels)

        # ...and cannot talk to the channel anymore
        await eve.usend('PRIVMSG #kick :I am still here')
        self.assertEqual(await eve.urecv(), ":ip6-localhost 404 kickeve #kick :Cannot send to channel\r\n")
        self.assertEqual(await bob.urecv(), "")

        # The reason defaults to the nick of the operator
        await eve.usend('JOIN #kick')
        await eve.urecv()
        await bob.urecv()
        await bob.usend('KICK #kick kickeve')
        self.assertEqual(await bob.urecv(), ':kickbob!~kickbob@::1 KICK #kick kickeve :kickbob\r\n')
        await eve.urecv()

        # An empty channel is dropped
        await bob.usend('KICK #kick kickbob')
        await bob.urecv()
        self.assertTrue(await waitfor(lambda: '#kick' not in self._servlocal.channels))

    async def atest_irc_operator_can_kick(self, nursery) -> None:
        await self.start_server(nursery)

        bob = await self.connect_user()
        await self.register(bob, 'kopbob')
        eve = await self.connect_user()
        await self.register(eve, 'kopeve')
        await bob.usend('JOIN #kop')
        await bob.urecv()

        # Not on the channel, not an operator of it, but an IRC operator
        eve.modes.add('o')
        await eve.usend('KICK #kop kopbob :server rules')
        self.assertEqual(await eve.urecv(), '')  # eve is not on the channel to see it
        self.assertEqual(await bob.urecv(), ':kopeve!~kopeve@::1 KICK #kop kopbob :server rules\r\n')

    async def atest_leaving_drops_operator(self, nursery) -> None:
        await self.start_server(nursery)

        bob = await self.connect_user()
        await self.register(bob, 'leavebob')
        eve = await self.connect_user()
        await self.register(eve, 'leaveeve')

        await bob.usend('JOIN #leave')
        await bob.usend('PART #leave')
        await waitfor(lambda: '#leave' not in self._servlocal.channels)
        await eve.usend('JOIN #leave')
        await eve.urecv()

        # A new channel with a new operator, bob does not keep his status
        await bob.urecv()
        await bob.usend('JOIN #leave')
        await bob.urecv()
        await eve.urecv()
        await bob.usend('KICK #leave leaveeve')
        self.assertIn('482', await bob.urecv())


class TestBans(AsyncTestCase, TestIRC):
    async def atest_ban(self, nursery) -> None:
        await self.start_server(nursery)

        bob = await self.connect_user()
        await self.register(bob, 'banbob')
        eve = await self.connect_user()
        await self.register(eve, 'baneve')

        await bob.usend('JOIN #ban')
        await bob.urecv()

        # Only operators can ban
        await eve.usend('MODE #ban +b banbob')
        self.assertEqual(await eve.urecv(), ":ip6-localhost 482 baneve #ban :You're not channel operator\r\n")

        # A bare nick is a nick!*@* mask, everyone on the channel hears of it
        await bob.usend('MODE #ban +b baneve')
        self.assertEqual(await bob.urecv(), ':banbob!~banbob@::1 MODE #ban +b baneve!*@*\r\n')

        # The ban list
        await bob.usend('MODE #ban b')
        reply = await bob.urecv()
        self.assertRegex(reply, r'^:ip6-localhost 367 banbob #ban baneve!\*@\* banbob!~banbob@::1 \d+\r\n')
        self.assertTrue(reply.endswith(':ip6-localhost 368 banbob #ban :End of channel ban list\r\n'))

        # A banned user cannot join
        await eve.usend('JOIN #ban')
        self.assertEqual(await eve.urecv(), ":ip6-localhost 474 baneve #ban :Cannot join channel (+b)\r\n")
        self.assertNotIn(eve, self._servlocal.channels['#ban'].users)
        self.assertEqual(await bob.urecv(), '')

        # Even under another nick, a hostmask ban catches them
        await bob.usend('MODE #ban +b *!*@*')
        await bob.urecv()
        eve2 = await self.connect_user()
        await self.register(eve2, 'baneve2')
        await eve2.usend('JOIN #ban')
        self.assertIn('474', await eve2.urecv())
        await bob.usend('MODE #ban -b *!*@*')
        await bob.urecv()

        # Unbanning lets them in
        await bob.usend('MODE #ban -b baneve')
        self.assertEqual(await bob.urecv(), ':banbob!~banbob@::1 MODE #ban -b baneve!*@*\r\n')
        await eve.usend('JOIN #ban')
        self.assertIn(':baneve!~baneve@::1 JOIN #ban\r\n', await eve.urecv())

    async def atest_ban_wildcards_and_unknown_modes(self, nursery) -> None:
        await self.start_server(nursery)

        bob = await self.connect_user()
        await self.register(bob, 'wildbob')
        eve = await self.connect_user()
        await self.register(eve, 'wildeve')

        await bob.usend('JOIN #wild')
        await bob.urecv()

        await bob.usend('MODE #wild +b wild*!*@*')
        await bob.urecv()
        await eve.usend('JOIN #wild')
        self.assertIn('474', await eve.urecv())

        await bob.usend('MODE #wild +z')
        self.assertEqual(await bob.urecv(), ':ip6-localhost 472 wildbob z :is unknown mode char to me\r\n')
        await bob.usend('MODE #wild +o')
        self.assertEqual(await bob.urecv(), ':ip6-localhost 461 MODE :Not enough parameters\r\n')

    async def atest_operators(self, nursery) -> None:
        await self.start_server(nursery)

        bob = await self.connect_user()
        await self.register(bob, 'opbob')
        eve = await self.connect_user()
        await self.register(eve, 'opeve')
        liz = await self.connect_user()
        await self.register(liz, 'opliz')

        await bob.usend('JOIN #ops')
        await bob.urecv()
        await eve.usend('JOIN #ops')
        await eve.urecv()
        await bob.urecv()

        # Giving @ to somebody who is not there, or does not exist
        await bob.usend('MODE #ops +o opliz')
        self.assertEqual(await bob.urecv(), ":ip6-localhost 441 opbob opliz #ops :They aren't on that channel\r\n")
        await bob.usend('MODE #ops +o nobody')
        self.assertEqual(await bob.urecv(), ":ip6-localhost 401 nobody :No such nick/channel\r\n")

        # Eve becomes an operator, can kick and ban
        await bob.usend('MODE #ops +o opeve')
        line = ':opbob!~opbob@::1 MODE #ops +o opeve\r\n'
        self.assertEqual(await bob.urecv(), line)
        self.assertEqual(await eve.urecv(), line)
        await bob.usend('NAMES #ops')
        self.assertIn(':@opbob @opeve\r\n', await bob.urecv())

        await eve.usend('MODE #ops +ob-o opliz somebody opbob')
        self.assertEqual(await eve.urecv(), ":ip6-localhost 441 opeve opliz #ops :They aren't on that channel\r\n"
                                           ':opeve!~opeve@::1 MODE #ops +b-o somebody!*@* opbob\r\n')
        await bob.urecv()

        # Bob lost it
        await bob.usend('MODE #ops +b whoever')
        self.assertIn('482', await bob.urecv())
