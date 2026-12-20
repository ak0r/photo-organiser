"""Immich backend: planned for phase 2.

It will read metadata through the Immich API, turn confirmed events into
albums and run Storage Template Migration, so Immich moves the files and its
database stays correct. Until then, the organiser refuses to move files in an
Immich library: moving them behind Immich's back breaks its database.
"""


class NotReady(RuntimeError):
    pass


def require():
    raise NotReady(
        "The Immich backend isn't built yet. Don't use the folder backend on an Immich library: "
        "moving files behind Immich's back breaks it. Use Immich's own albums and Storage "
        "Template Migration for now."
    )
