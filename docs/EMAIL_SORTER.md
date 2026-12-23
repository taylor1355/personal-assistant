# Email sorter (PA-24)

Sorts mail on the PC with approved rules and a local model. So far it only reads: it can't label, archive, send or delete anything, and nothing runs it by itself.

## What it keeps and what it shows

| Where | What |
|---|---|
| The data folder on the PC | The read-only Gmail sign-in, the approved rules (`rules.yaml`), and a record of decisions: message id, sender, category and unsubscribe link, for 100 days, plus the ids of mail still to sort. Never a subject or any text |
| Its output | Counts only |
| Google | Requests to read mail |
| Anywhere else | Nothing |

Whoever can open the data folder can read all the mail, so it must be closed to assistant sessions. Set up a separate Windows account for those first.

## Setup

Do these yourself, not through an assistant session.

1. Make a folder outside any git repo, such as `%LOCALAPPDATA%\personal-assistant\mail`. Your user folder is closed to other standard accounts by default.
2. In the Google Cloud project that the calendar uses, enable the Gmail API. The same Desktop client works. While the project's publishing status is "Testing", Google ends the sign-in after 7 days, and you repeat step 3.
3. Sign in. This opens your browser and saves the sign-in without showing it:

   ```powershell
   pa_mcp\.venv\Scripts\python.exe scripts\google_oauth_setup.py gmail `
     --client-secret <client_secret.json> `
     --token-out "$env:LOCALAPPDATA\personal-assistant\mail\gmail_sign_in.json"
   ```

4. Sort once:

   ```powershell
   uv run --project agent python -m personal_assistant_agent.mail.run `
     --data "$env:LOCALAPPDATA\personal-assistant\mail" --model <model>
   ```

To undo it, remove the app under "Third-party apps & services" in your Google account and delete the folder.

## Rules

`rules.yaml` is a list. Each rule names one sender or one domain, and a category that never needs a reply: `newsletter`, `marketing`, `receipt` or `notification`.

```yaml
- sender: news@shop.example
  category: marketing
- domain: parcels.example
  category: receipt
```

A rule only matches mail that Gmail tied to that sender.

## Limits

- The run doesn't check whether the PC is busy yet. The shared compute pool (PA-147) will do that, so run it by hand until then.
- If the output says that Gmail confirmed almost no senders, Gmail's headers differ from what `mail/message.py` expects. Rules and unsubscribes then stay off, which is the safe side.
