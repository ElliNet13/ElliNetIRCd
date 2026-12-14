"""Values shared by the server and its commands."""

NICKSERV = "NickServ"
IDENTIFY_HELP = f"/msg {NICKSERV} IDENTIFY <password>"
MAX_TARGETS = 4  # most recipients of one PRIVMSG
MAX_MODES = 4  # most mode changes with a parameter handled by one MODE command
