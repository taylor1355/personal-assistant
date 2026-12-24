# Email sorter (PA-24)

Sorts mail on the PC with approved rules and a local model. So far it only reads: it can't label, archive, send or delete anything, and nothing runs it by itself.

## What it keeps and what it shows

| Where | What |
|---|---|
| The data folder on the PC | The read-only Gmail sign-in, the approved rules (`rules.yaml`), and a record of decisions: message id, sender, category and unsubscribe link, for 100 days, plus the ids of mail still to sort. The comparison adds your label names (`labels.yaml`) and a list of disagreements. Never a subject or any text |
| Its output | Counts only |
| Google | Requests to read mail |
| Anywhere else | Nothing |

Whoever can open the data folder can read all the mail. So the sorter gets a Windows account of its own. That keeps the folder closed to every assistant session that runs as you, whichever project it's for.

## Setup

Do these yourself, not through an assistant session.

1. **Make the account.** In Settings > Accounts > Other users, add an account without a Microsoft sign-in, for example `mail-sorter`. Leave it a standard user and give it a password that you don't save where sessions can read it.
2. **Allow Gmail in your Google project.** In the Google Cloud project that the calendar uses, enable the Gmail API. The same Desktop client works. While the project's publishing status is "Testing", Google ends the sign-in after 7 days, and you repeat step 5.
3. **Sign in to Windows as `mail-sorter`** and do the rest there. Install [uv](https://docs.astral.sh/uv/), clone this repo, and copy the client's `client_secret.json` into `%LOCALAPPDATA%`.
4. **Make the data folder,** outside the repo:

   ```powershell
   mkdir "$env:LOCALAPPDATA\mail"
   ```

5. **Sign in to Google.** This opens the browser and saves the sign-in without showing it:

   ```powershell
   uv run --no-project --with google-auth-oauthlib python scripts\google_oauth_setup.py gmail `
     --client-secret "$env:LOCALAPPDATA\client_secret.json" `
     --token-out "$env:LOCALAPPDATA\mail\gmail_sign_in.json"
   ```

6. **Sort once.** The first run also installs the repo's packages:

   ```powershell
   uv run --project agent python -m personal_assistant_agent.mail.run `
     --data "$env:LOCALAPPDATA\mail" --model <model>
   ```

7. **Check the lock.** Back in your own account, this should say that access is denied:

   ```powershell
   dir C:\Users\mail-sorter\AppData\Local\mail
   ```

If your account is an administrator and you open `mail-sorter`'s folder in File Explorer, Windows offers "Continue". Don't press it: [it gives your account lasting access](https://support.microsoft.com/kb/950934), and every session in it too. For the same reason, don't run assistant sessions as administrator.

To undo it all, remove the app under "Third-party apps & services" in your Google account, then remove the Windows account.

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

1. The first run writes your label names to `labels.yaml` in the data folder, and stops. Beside each label the other service uses, put the category it stands for, or `needs_reply`. Labels whose name already says it are filled in, so check that those are the service's and not your own. Leave the rest as `null`.
2. Later runs print the counts, which are safe to share, and write `disagreements.txt` to the data folder. It names senders and links to each message, so that you can judge who was right. Don't share that one.

A label for mail that needs a reply usually goes away once you've answered, so that count only covers mail still waiting.

## Limits

- The sorter's account protects the sign-in and the record, not the text on its way to the model. Ollama normally runs in your account. A session that runs as you could turn on Ollama's debug log, or put another program on its port, and see the mail that is sorted from then on. Nothing does this by accident, but it's a gap. Closing it means running Ollama in an account of its own (PA-148).
- The run doesn't check whether the PC is busy yet. The shared compute pool (PA-147) will do that, so run it by hand until then.
- If the output says that Gmail confirmed almost no senders, Gmail's headers differ from what `mail/message.py` expects. Rules and unsubscribes then stay off, which is the safe side.
