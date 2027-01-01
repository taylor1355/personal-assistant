"""Email sorting on the PC (PA-24).

Nothing here logs what a message says. Two modules open connections:
``local_model`` to this PC alone, and ``gmail`` to Google with a key that can
only read. Nothing here can change the mailbox. See docs/EMAIL_SORTER.md.

- ``message``: raw mail -> the few fields the sorter needs
- ``rules``: approved rules that settle easy mail without the model
- ``local_model``: asks a model on this PC about the rest
- ``sorter``: runs a batch, and gives way when the PC is busy
- ``proposals``: new rules, unsubscribes and spam marks to put to the user
- ``compare``: how often the sorter agrees with another one, as counts
- ``gmail``: new mail, read-only
- ``store``: past decisions and answered proposals, in one file on this PC
- ``run``: one run from mailbox to record, with counts as output
- ``check_model``: tries a model on the made-up mail in ``samples.yaml``
- ``survey``: what real mail is like beside that test, as counts; it uses
  ``kinds``, ``shape``, ``survey_store`` and ``survey_report``, and is described
  in docs/EMAIL_SURVEY.md
- ``scheduled``: the sorter, the comparison and the survey, unattended; it asks
  ``room`` whether the PC is free, and writes the counts to files
- ``judge``: the user says what some of that mail really is. The only part that
  shows mail, in the user's own window
"""
