# Email sorter (PA-24)

Sorts mail on the PC with approved rules and a local model. So far it only reads: it can't label, archive, send or delete anything, and nothing runs it by itself.

## What it keeps and what it shows

| Where | What |
|---|---|
| The data folder on the PC | The read-only Gmail sign-in, the approved rules (`rules.yaml`), and a record of decisions: message id, sender, category and unsubscribe link, for 100 days, plus the ids of mail still to sort. The comparison adds your label names (`labels.yaml`) and a list of disagreements, and the survey adds its own record (`survey.sqlite`). Never a subject or any text |
| Its output | Counts only |
| Google | Requests to read mail |
| Anywhere else | Nothing |

Whoever can open the data folder can read all the mail. So the sorter gets a Windows account of its own. That keeps the folder closed to every assistant session that runs as you, whichever project it's for.

## Setup

Do this yourself, not through an assistant session. Your part is the Windows account, a Google client and the sign-in. A script does the rest. It takes one sitting, and nothing in Gmail changes.

1. **Make the account.** Open Settings > Accounts > Other users > Add account. Choose "I don't have this person's sign-in information", then "Add a user without a Microsoft account". Name it `mail-sorter`. Leave it a standard user, and give it a password that you don't save where sessions can read it.
2. **Check that Ollama is running,** then switch to the new account with Start > your picture > Switch user, or lock the screen and pick it there. Don't sign out: Ollama runs in your account, and [signing out closes it](https://support.microsoft.com/accounts-billing/security/user-account-access-in-windows), while switching leaves it running.
3. **As `mail-sorter`, start the script.** In an ordinary PowerShell window, not as administrator:

   ```powershell
   cd $env:USERPROFILE
   git clone https://github.com/taylor1355/personal-assistant.git
   cd personal-assistant
   powershell -ExecutionPolicy Bypass -File scripts\setup_email_sorter.ps1
   ```

   If it says that `git` isn't found, install Git for Windows for all users and open PowerShell again.

4. **Do the parts it asks you for:**
   - **Google client:** it opens Google's [Personal mode](https://support.google.com/cloud/answer/15544987). Sign in only to the account whose mail you want sorted, create a new project, choose "Desktop app", read and accept the terms, and press "Download JSON" before you close the window. The script finds the file. The project is the sorter's own, not the calendar's. Only your account can use it, and its sign-in doesn't end after 7 days as it does in a project in "Testing".
   - **Gmail API:** it opens the page in that project. Press "Enable".
   - **Sign-in:** Google should ask only to view your email. Afterwards, sign out of Google in that browser. The sorter doesn't need it, and a browser session could do far more than read mail.
   - **First run:** close games and Godot runs, then press Enter. It sorts up to 50 messages from the last two days. The output is counts only, so it's safe to share. If "from a sender Gmail confirmed" is close to zero, see Limits.
5. **Back in your own account, check the lock.** This should say that access is denied:

   ```powershell
   dir C:\Users\mail-sorter\AppData\Local\mail
   ```

If the script stops, it says why, and the same command goes on from there. Once everything is set up, that command only sorts new mail. It uses `qwen3.8:27b`. For another model that Ollama has, add `-Model` and its name. If the Gmail sign-in stops working, add `-SignInAgain`.

Run every other command on this page as `mail-sorter` in the `personal-assistant` folder. If PowerShell doesn't find `uv`, open a new window.

If your account is an administrator and you open `mail-sorter`'s folder in File Explorer, Windows offers "Continue". Don't press it: [it gives your account lasting access](https://support.microsoft.com/kb/950934), and every session in it too. For the same reason, don't run assistant sessions as administrator.

To undo it all, remove the app under "Third-party apps & services" in your Google account, delete its Google project, then remove the Windows account.

## Rules

`rules.yaml` is a list. Each rule names one sender or one domain, and a category that never needs a reply: `newsletter`, `marketing`, `receipt` or `notification`.

```yaml
- sender: news@shop.example
  category: marketing
- domain: parcels.example
  category: receipt
```

A rule only matches mail that Gmail tied to that sender.

## Compare it with your current sorter

While another service still labels your mail, this counts how often the two agree. Run it as `mail-sorter` too:

```powershell
uv run --project agent python -m personal_assistant_agent.mail.side_by_side `
  --data "$env:LOCALAPPDATA\mail"
```

1. The first run writes your label names to `labels.yaml` in the data folder, and stops. Beside each label the other service uses, put the category it stands for, or `needs_reply`. Labels whose name already says it are filled in, so check that those are the service's and not your own. `personal` and `other` are never filled in for you. Leave the rest as `null`.
2. Later runs print the counts, which are safe to share, and write `disagreements.txt` to the data folder. It names senders and links to each message, so that you can judge who was right. Don't share that one.

A label for mail that needs a reply usually goes away once you've answered, so that count only covers mail still waiting. Mail that the sorter was unsure about is counted apart there.

## Measure it on your real mail

[EMAIL_SURVEY.md](EMAIL_SURVEY.md) samples three months of mail, shows what the made-up test leaves out, and lets you grade the sorter. It keeps `survey.sqlite` in the same data folder.

## Limits

- The sorter's account protects the sign-in and the record, not the text on its way to the model. Ollama normally runs in your account. A session that runs as you could turn on Ollama's debug log, or put another program on its port, and see the mail that is sorted from then on. Nothing does this by accident, but it's a gap. Closing it means running Ollama in an account of its own (PA-148).
- The run doesn't check whether the PC is busy yet. The shared compute pool (PA-147) will do that, so run it by hand until then.
- If the output says that Gmail confirmed almost no senders, Gmail's headers differ from what `mail/message.py` expects. Rules and unsubscribes then stay off, which is the safe side.
