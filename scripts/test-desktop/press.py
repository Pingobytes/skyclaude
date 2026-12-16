"""Test only: answers the share question of the private test desktop."""
import sys
import time

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402


def walk(n, depth=0):
    if n is None or depth > 25:
        return
    yield n
    for i in range(min(n.get_child_count(), 60)):
        try:
            yield from walk(n.get_child_at_index(i), depth + 1)
        except Exception:
            pass


end, picked = time.time() + 11, False
while time.time() < end:
    desk = Atspi.get_desktop(0)
    for i in range(desk.get_child_count()):
        app = desk.get_child_at_index(i)
        if not app or "portal" not in (app.get_name() or ""):
            continue
        for n in walk(app):
            name, role = (n.get_name() or ""), n.get_role_name()
            print(role, repr(name), flush=True)
            if role == "check box" and "restor" in name.lower() and not n.get_state_set().contains(Atspi.StateType.CHECKED):
                n.get_action_iface().do_action(0)
            elif not picked and role == "button" and "virtual" in name.lower():
                n.get_action_iface().do_action(0)
                picked = True
                time.sleep(0.5)
            elif picked and name.lower().replace("&", "") in ("share", "allow"):
                n.get_action_iface().do_action(0)
                sys.exit()
    time.sleep(0.4)
