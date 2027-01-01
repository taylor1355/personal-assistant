# Jobs for the PC (PA-143)

Claude works in the cloud, and the assistant lives on the PC. Until now every step there needed the user to pass it on. This queue runs the routine ones by itself and nothing else.

## The split

| Runs without asking | Kind |
|---|---|
| Read-only checks: the code's version, whether the assistant and Ollama run | `status` |
| The repo's tests, on the code the live assistant uses | `tests` |
| Moving the live checkout to what is merged on `main` | `update` |
| Restarting the assistant, but not around the 7 AM briefing | `restart` |
| Starting the email sorter now | `sort-mail` |
| The sorter's counts from its last run | `mail-counts` |

Everything else still goes to the user: administrator rights, system settings, deleting files, and any step that isn't on the list. Those aren't kinds, so the queue can't do them, whoever asks.

Reading mail or the journal is allowed too, but it isn't a kind, because the answer would have to travel through Linear. See [How Claude keeps up](#how-claude-keeps-up).

## Ask for a job

Make an issue in Linear's **PC jobs** project, team PA, whose title is the kind, such as `tests`. The description isn't read. The PC looks every five minutes, does one job at a time, answers in a comment, and closes the issue as Done or Canceled.

## Where a job comes from, and what that proves

A job runs only if all of this holds:

1. It is in the "PC jobs" project, and its title is exactly one of the kinds.
2. Linear says that the owner of the PC's key made it. Issues from mail, Slack, GitHub, a bot or another person are refused.
3. It is less than 24 hours old, and there were fewer than 24 in the past day.
4. The PC hasn't taken it before. It keeps that record itself, so reopening an issue does nothing.

**This doesn't prove that the user, or Claude, asked.** To Linear, everything that holds the user's access looks like the user: the user, Claude's connection, and the assistant on the PC. The assistant's own tools can't choose a project (the one for life-tasks always uses Personal), so a mail or a journal entry that talks it into something gets no job that way. A program with the key itself could.

So the list is what protects the PC, not the check. A job has no arguments and its text is never read by a model or run as a command. Somebody who got past the check could make the PC run its tests, move to merged code or restart the assistant, up to 24 times a day. Hold every new kind to that: **would it be all right if a stranger asked for it?**

`update` brings in whatever is merged, this list included. So a change to `pc_jobs/` is the user's to merge, like anything on permissions.

## How Claude keeps up

Two ways to follow the user's mail and journal were weighed:

| | Reading directly | A digest from the local assistant |
|---|---|---|
| What Claude misses | Nothing | Whatever the local model leaves out or gets wrong |
| What leaves the PC | Every text it opens | A few lines a day |
| Codes and reset links | Claude sees them if it opens that mail | Can be left out before anything is written |
| A mail that tries to give orders | Claude reads its full text | Only a summary reaches Claude, though it can still carry some of it |
| Cost | Grows with the mail | Small and steady |

**Recommended: the digest every day, and the mail itself when a line in the digest calls for it.** Either way, what a mail or a journal entry says is never an instruction.

The digest isn't built. It names people and events, so it can't go through Linear or this public repo. Where it goes is the user's choice.

## Set up, watch, stop

It needs the "PC jobs" project in Linear, and one command from the live checkout, without an administrator:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install_pc_jobs_task.ps1
```

The log is `%LOCALAPPDATA%\pc-jobs\log.txt`. `-Uninstall` stops it all.
