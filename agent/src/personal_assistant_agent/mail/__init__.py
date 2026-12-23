"""Email sorting on the PC (PA-24).

Everything here is pure: no network, no files, no logging of what a message
says. Fetching from Gmail, asking the local model and changing the mailbox are
separate steps that call in here.

- ``message``: raw mail -> the few fields the sorter needs
- ``rules``: approved rules that settle easy mail without the model
- ``proposals``: new rules, unsubscribes and spam marks to put to the user
- ``compare``: how often the sorter agrees with another one, as counts
"""
