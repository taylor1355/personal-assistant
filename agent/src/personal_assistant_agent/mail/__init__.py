"""Email sorting on the PC (PA-24).

Nothing here logs what a message says, and only ``local_model`` opens a
connection, to this PC alone. Fetching from Gmail and changing the mailbox are
separate steps that call in here.

- ``message``: raw mail -> the few fields the sorter needs
- ``rules``: approved rules that settle easy mail without the model
- ``local_model``: asks a model on this PC about the rest
- ``sorter``: runs a batch, and gives way when the PC is busy
- ``proposals``: new rules, unsubscribes and spam marks to put to the user
- ``compare``: how often the sorter agrees with another one, as counts
- ``check_model``: tries a model on the made-up mail in ``samples.yaml``
"""
