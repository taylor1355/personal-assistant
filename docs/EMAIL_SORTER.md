# Email sorter (PA-24)

Sorts mail on the PC with approved rules and a local model. It runs every three hours and only reads: it can't label, archive, send or delete anything.

## What it keeps and what it shows

| Where | What |
|---|---|
| `%LOCALAPPDATA%\mail`, the data folder | The Google client and the read-only Gmail sign-in, the approved rules (`rules.yaml`), and a record of decisions: message id, sender, category and unsubscribe link, for 100 days, plus the ids of mail still to sort. The comparison adds your label names (`labels.yaml`) and a list of disagreements, and the survey adds its own record (`survey.sqlite`). Never a subject or any text |
| `results` in that folder, and the output of a run by hand | Counts only |
| Google | Requests to read mail |
| Anywhere else | Nothing |

## Who can read the mail

The sorter runs in your own Windows account, so an assistant session there can start it and read its results. Sessions may read your mail. They must not open `client_secret.json` or `gmail_sign_in.json`, and must not repeat passwords, codes or reset links that stand in a mail.

**That is a rule, not a lock.** Every program in your account can open the sign-in, and whoever holds it can read all your mail from anywhere until you withdraw it. Mail also carries sign-in codes and reset links, so it can open other accounts. A Windows account just for the sorter would have kept sessions out for good, but then every run would be yours to start.

To back the rule up, add these lines to `permissions.deny` in `.claude\settings.json` in your Windows user folder. They stop Claude Code's own file tools in every project, though not every command a session could run:

```json
"Read(~/AppData/Local/mail/client_secret.json)",
"Read(~/AppData/Local/mail/gmail_sign_in.json)"
```

## Setup

An assistant session can run this, from the checkout that the live assistant uses. It needs no administrator:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_email_sorter.ps1
```

Your part is in the browser, at the PC or over remote desktop:

1. **Google client:** Google's [Personal mode](https://support.google.com/cloud/answer/15544987) opens. Sign in to the account whose mail you want sorted, create a new project, choose "Desktop app", read and accept the terms, and press "Download JSON" before you close the window. The project is the sorter's own, not the calendar's. Only your account can use it, and its sign-in doesn't end after 7 days as it does in a project in "Testing".
2. **Sign-in:** Google should ask only to view your email.
3. **Gmail API:** if its page opens, press "Enable".

The script waits half an hour for each, finds the file in Downloads, sets up a scheduled task and shows the first counts. If it stops, it says why, and the same command goes on from there. It uses `qwen3.8:27b`; `-Model` picks another that Ollama has. If the sign-in stops working, add `-SignInAgain`. After moving the repo, add `-ScheduleOnly`.

If "from a sender Gmail confirmed" is close to zero in the counts, see Limits.

**To stop it,** run the script with `-Stop`. To undo it all, also remove the app under "Third-party apps & services" in your Google account, delete its Google project, and delete the data folder.

## Each run

The task `PA-EmailSorter` starts at 2:15 and every three hours after that. It sorts new mail, compares with the labels in Gmail, and goes on with the [survey](EMAIL_SURVEY.md) until that is complete, for 45 minutes at most. Each part replaces one file in `results`: `sorter.txt`, `comparison.txt` and `survey.txt`.

It gives way to everything else. Before every email it checks that the graphics card and Windows have memory to spare, and otherwise leaves the mail for a later run and says so. At the end it unloads the model.

It runs whatever is on the checkout's current commit, so a merge reaches it with the next update of that checkout.

To run a part by hand, in the repo's folder:

```powershell
uv run --project agent python -m personal_assistant_agent.mail.run `
  --data "$env:LOCALAPPDATA\mail" --model qwen3.8:27b
```

## Rules

`rules.yaml` is a list. Each rule names one sender or one domain, and a category that never needs a reply: `newsletter`, `marketing`, `receipt` or `notification`.

```yaml
- sender: news@shop.example
  category: marketing
- domain: parcels.example
  category: notification
```

A rule only matches mail that Gmail tied to that sender.

## Compare it with your current sorter

While another service still labels your mail, this counts how often the two agree. Every scheduled run does it. By hand:

```powershell
uv run --project agent python -m personal_assistant_agent.mail.side_by_side `
  --data "$env:LOCALAPPDATA\mail"
```

- **Labels:** the first run writes your label names to `labels.yaml` in the data folder, with what each stands for where its name says it, like "Newsletter" or "To Reply". The output lists the categories it found that way. Correct the file only if one is missing, or if a label of your own has such a name. `personal` and `other` are never filled in.
- **Results:** the counts are safe to share. `disagreements.txt` in the data folder names senders and links to each message, so that you can judge who was right. Don't share that one.

A label for mail that needs a reply usually goes away once you've answered, so that count only covers mail still waiting. Mail that the sorter was unsure about is counted apart there.

## Measure it on your real mail

[EMAIL_SURVEY.md](EMAIL_SURVEY.md) samples three months of mail, shows what the made-up test leaves out, and lets you grade the sorter. It keeps `survey.sqlite` in the same data folder.

## Limits

- The check for free memory is only a look at the moment. The shared compute pool (PA-147) will replace it, so that the sorter and Folkways' test runs know of each other.
- The task runs only while you are signed in to Windows. A locked screen is fine.
- If the output says that Gmail confirmed almost no senders, Gmail's headers differ from what `mail/message.py` expects. Rules and unsubscribes then stay off, which is the safe side.
