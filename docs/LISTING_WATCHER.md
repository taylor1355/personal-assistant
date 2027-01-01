# Listing watcher

Looks for homes for sale around Ellijay, Georgia, and points out the ones priced below the most you could pay and still reach your target. It uses no model, contacts nobody, and runs only when you run it.

## What it keeps and what it shows

| Where | What |
|---|---|
| The data folder on the PC | The RentCast key, your criteria (`criteria.yaml`), the homes seen with their price changes (`homes.sqlite`), and the full report (`report.md`) |
| Its output | Public facts only: address, price, size, days for sale, price cuts, counts. Never your price limit, target or loan. Which homes it picks still hints at your price range |
| RentCast | The center and radius of the search and the kinds of home. Never a price |
| Anywhere else | Nothing |

The seller's agent's name and phone number come with each listing and are dropped.

## Setup

1. **Open the account.** Sign up at [RentCast's API dashboard](https://app.rentcast.io/app/api), choose the free plan and create an API key. In the key's security settings, limit it to the sale listings endpoint.
2. **Make the data folder,** outside the repo, and copy the example into it:

   ```powershell
   mkdir "$env:LOCALAPPDATA\listings"
   copy config\listings.yaml.example "$env:LOCALAPPDATA\listings\criteria.yaml"
   ```

3. **Save the key.** Paste it into the empty file that this opens, then save:

   ```powershell
   notepad "$env:LOCALAPPDATA\listings\rentcast_key.txt"
   ```

4. **Fill in your criteria.** Set the three settings marked REQUIRED, and replace the cost guesses as you get quotes:

   ```powershell
   notepad "$env:LOCALAPPDATA\listings\criteria.yaml"
   ```

5. **Look once:**

   ```powershell
   uv run --project agent python -m personal_assistant_agent.listings.run --data "$env:LOCALAPPDATA\listings"
   ```

6. **Check what RentCast covers.** Compare the "homes for sale" count with a search for the same kind of home on a listing site. If RentCast misses many cabins, the watcher will too.

To undo it all, delete the key on RentCast's dashboard, then the data folder.

## How it decides

1. **Rule out** homes of another kind, in another county, above `max_price`, or with fewer bedrooms than `min_bedrooms`. A home without a bedroom count is left out too.
2. **Work out the highest price** at which a year's income, after running costs, tax, insurance, association fees and any loan, still gives your target return on the cash you put in. That cash is the price or the down payment, plus closing costs and furnishing.
3. **Compare** it with the asking price:

| When | Alert |
|---|---|
| At or below your highest price | The next run |
| Up to `near_share` above it, or twice that if the price was cut in the last 14 days | The weekly look |
| Anything else | None, but it's remembered |

A home is alerted again only when its price falls, or when it moves up to the first row.

## Requests and cost

The first run and one run a week read every home in the area, 500 to a request. That is when price cuts and sold homes show up. Other runs ask only for new listings, with one request. A weekly look that stops partway keeps what it got and is tried again after 3 days. Daily runs come to about 36 requests in 31 days if the area holds fewer than 1,000 matching homes.

RentCast's free plan has 50 a month. It charges for more instead of refusing them, so the watcher counts its own and stops at `max_requests`.

## Limits

- **It hasn't run against the real service.** The tests answer from RentCast's documentation.
- **The income figures are estimates.** One wrong number moves every result.
- **A listing doesn't show what decides a rental:** the septic permit, which sets how many guests the county allows, community rules, and whether the home is inside the city. Alerts name these as still to check.
- **An unknown association fee counts as zero,** and the alert says to check it.
- **Addresses are written by strangers.** They are cleaned, but if a model ever reads the output, treat it as text and give that model no tools.
- **No alerts reach your phone yet,** and no schedule runs it.
