# Email survey (PA-24)

The sorter's model test is 59 made-up emails. This measures how real mail differs from them, on the PC, and prints counts only. It answers three questions:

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

## What a sample of real mail showed

An assistant session read a random sample of the user's mail with read-only access and compared it with the test. Only the lessons are here, because this file is public. The sample was sorted by sender, subject and first lines, so it shows which mail the test lacked, not how often the sorter is right. No model has been graded on it.

**Covered by the made-up test.** Every kind has at least one email, and these forms do too:

- a person writing through a service's address, such as a host on a booking site, who waits for an answer
- one address that sends both promotions and something that matters, such as a change of terms
- a promotion dressed as a reply or as a statement
- a long newsletter that asks for replies, and a reply with the older conversation below it
- an offer whose plain text is only the footer

The test isn't weighted like real mail. Some of its kinds, such as deliveries and pitches, are far more common in it than in a mailbox, so "category right" isn't the share of real mail that would be right.

**Where mail fits two categories,** the definitions in `local_model.py` settle it:

| Mail | Category |
|---|---|
| Bill, paid or still due | receipt |
| Payment, transfer or trade that went through | receipt |
| Payment that failed | notification |
| Statement or document to view, change of terms, activity in an app | notification |
| Product tips, deals the reader signed up for, a price drop on a wishlist | marketing |
| Request for a donation, a review or a survey answer | marketing |
| New match for a saved search, notice to all residents | notification |
| Appointment reminder | calendar |

**Open, in the parser.** The test gives the model its text directly, so it can't catch these. `message.py` prefers the plain part whenever it has any text:

- **HTML source sent as the plain part.** The styles at its top can fill all 6,000 characters, and the model sees none of the message.
- **A plain part that is only a footer,** or only says "view this in your browser". The HTML holds the message, and the model never gets it.
- **Long tracking links in the plain part.** They can use up most of the 6,000 characters. Links in HTML are dropped.

**Open, in the design:**

- **Mail that needs something done but no reply.** A failed payment, a form to sign or a change of terms with a deadline can only be `needs_reply: false`. That makes it look the same as mail to put aside, and a rule for its sender would do so without asking the model. The judging step counts this mail.
- **Senders that mix.** Five messages that don't matter can earn an address a rule proposal, and `rules.py` assumes that such mail never needs a reply. The survey counts regular senders who got more than one category.
