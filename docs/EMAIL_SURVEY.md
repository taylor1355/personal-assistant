# Email survey (PA-24)

The sorter's model test is 34 made-up emails. This measures how real mail differs from them, on the PC, and prints counts only. It answers three questions:

1. **What kinds of mail come in, and which have no made-up email?**
2. **How often is the sorter right on real mail, and what do its mistakes cost?**
3. **Where do the categories themselves not fit?**

## Run it

First do the setup in [EMAIL_SORTER.md](EMAIL_SORTER.md). Then run all of this as `mail-sorter`, not through an assistant session. Run it in the `personal-assistant` folder, while nothing else needs the graphics card.

1. **Get the current code:**

   ```powershell
   git pull
   ```

2. **Survey the mail.** The first time, it may only write your label names to `labels.yaml` in the data folder and stop. Fill that in as [the comparison](EMAIL_SORTER.md#compare-it-with-your-current-sorter) describes, then run it again:

   ```powershell
   uv run --project agent python -m personal_assistant_agent.mail.survey `
     --data "$env:LOCALAPPDATA\mail" --model qwen3.6:27b
   ```

   It reads up to 500 messages and asks the model two questions about each. Ctrl+C stops it, and the same command goes on from there.

3. **Say what some of the mail really is.** This shows up to 15 messages from each category, one at a time, without the sorter's answer. Type a number for each. News of a delivery is a notification, and a receipt records an order, a payment or a booking. You can stop with `q` and go on later:

   ```powershell
   uv run --project agent python -m personal_assistant_agent.mail.judge `
     --data "$env:LOCALAPPDATA\mail"
   ```

   **This window shows mail, so don't copy anything from it.** Close it when you're done.

4. **Get the counts.** Open a new PowerShell window in the same folder and run the command from step 2 again. It reads nothing more and prints the result. That output is made to be shared.

To grade another model on the same mail, run step 2 with its name. Your answers from step 3 count for it too. To start over with other mail, delete `survey.sqlite` from the data folder.

## What it reads, keeps and prints

It reads the last 90 days: a list of message ids, up to 400 messages picked at random, and up to 100 that you answered. To find those, it asks Gmail for the ids, times and labels of conversations you sent mail in, not for their text. All of it uses the same read-only sign-in, and nothing in Gmail changes. It never touches the sorter's own record, so it can't lead to a rule proposal.

| Where | What |
|---|---|
| `survey.sqlite` in the data folder | Message ids, senders, the model's answers, the form of each message (such as its length), and your judgments. Never a subject or any text |
| The survey's output | Counts by category, by kind and by form |
| The judging window | Mail, one message at a time. It is cleared after each one, and the command refuses to run where another program reads its output |

Two rules decide what is printed:

- **Numbers that describe your mail are rounded to 5, and 1 to 4 shows as "under 5".** Properties of the mail are never crossed with each other, because a cell like "personal mail in another language" can come down to one person.
- **Numbers that grade a sorter are exact,** with how much mail it was graded on. They cover how often two sorters agree overall, the mail you answered and the mail you judged. They name only the sorter's own categories and kinds.

No kind names a subject that people may want to keep to themselves, such as health, faith or a job search. Such mail counts under what it is, like "appointment".

## What the numbers can show

| Number | How far to trust it |
|---|---|
| Share of a category or kind, from 400 random messages | Within about 5 points. A kind that makes up 1% of mail is missed less than one time in 50. One at 0.5% is missed one time in 7, so "none" doesn't mean never |
| "Sorted as X: 15 of 15 right" | Means at least about 80% right. Fifteen will show up a category that is often wrong, but they can't prove one good |
| "Right over all mail" | An estimate with its range. Each category counts by its share of the mail, because rare ones are judged as often as frequent ones |
| Your current service's labels | A second opinion, not the truth. The last line grades both on the same judged mail |
| Mail you answered | Shows replies that the sorter would miss, without any judging. But not all of it needed an answer, and mail that you should have answered isn't in it |
| Kinds | The model's own word. Good for finding what the test lacks, not for exact shares |

Spam isn't covered, because Gmail keeps it out before the sorter sees it.

## Gaps visible without any real mail

This part is reasoning about the test and the code, not evidence from a mailbox. The survey shows which of these matter.

**Kinds with no made-up email.** Nine of the 22 kinds: bills, documents ready to view, appointment reminders, sign-in codes, social activity, alerts for new matches, product news, requests for a review or donation, and mail to a group. Four more have only one. Marketing has six, two of them attacks on the model.

**The form of the mail.** Every made-up email is 67 to 202 characters of plain text. The sorter reads up to 6,000, and the test skips the parser. So these are untested together with the model:

- long mail, and mail that is cut off
- HTML-only mail, and mail whose text is all in pictures
- a plain part that only says "view this in your browser", which the sorter reads instead of the HTML
- a reply with the older conversation quoted below it

**Mail that fits two categories.** A parcel notice was the first miss of this type, so news of a delivery now counts as a notification by definition.

| Mail | Could be |
|---|---|
| Bill, "your statement is ready" | receipt or notification |
| Appointment reminder | calendar or notification |
| Product tips and news | newsletter, marketing or notification |
| Alert for new listings or prices | newsletter, marketing or notification |
| Message to a club or class | personal, newsletter or other |
| Request for a review or donation | marketing, cold_email or other |

**Two gaps in the design, not the test:**

- **Mail that needs something done but no reply.** A failed payment, a form to sign or a bill due soon can only be `needs_reply: false`. That makes it look the same as mail to put aside, and a rule for its sender would do so without asking the model. The judging step counts this mail.
- **Senders that mix.** A comment from a shared document can wait for an answer while most mail from that address doesn't. Five that don't can earn the address a rule proposal, and `rules.py` assumes that such mail never needs a reply. The survey counts regular senders who got more than one category.
