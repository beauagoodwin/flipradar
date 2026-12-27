# FlipRadar local intake (Windows or Mac)

## What this does

GitHub Actions and Discord stay automatic. You manually review actual completed eBay sales in your normal browser or use an expressly authorized data export. A local Python importer handles cost pre-screening, IDs, dates, exact-item attestations, rolling 60/14-day demand, volume, ROI, and the GitHub handoff. It **does not** sign into or automate eBay, capture cookies, extract data from a protected session, or replay private APIs.

You need Python 3.10+ and Git. Git authentication uses your existing Git client, not an embedded token. No package installs, proxy subscriptions or paid data services.

### 1. Set up once

```sh
git clone https://github.com/beauagoodwin/flipradar.git
cd flipradar
python local_import.py init
```

On Mac use `python3` if `python` is unavailable; on Windows `py -3` also works. If you already cloned, update with `git pull --ff-only`. Open `.local-input/candidates.csv` and `.local-input/completed.csv` in your spreadsheet editor. Files in that folder are ignored by Git. **Do not add private or copyrighted export material, customer details, cookies or account credentials to the public repository.** Only use records you are permitted to share publicly. If a data source does not allow redistribution, keep it local; do not publish it.

### 2. Screen candidates first

Open [watchlist.json](watchlist.json) to find exact retailer product links and matching product IDs. Enter one candidate per directly checked exact item (same model, variant/assortment, size, condition and retailer). Only exact locked entries qualify; review and add appropriate IDs to the watchlist if needed. Candidate fields:

- product_id, name, retailer, url: exact watchlist entries.
- retail_price, inbound, outbound: USD single-unit price, actual inbound shipping (0 only documented no-fee pickup/delivery), estimated outbound postage. Outbound minimum $6.
- observed_at: date/time you checked the retail price, in ISO timezone form; for example `2026-12-27T12:00:00-06:00`. Refresh as needed, no older than 24 hours.
- seller_verified: true only when verified first-party; seller_name: retailer's name; seller_type: first_party.
- evidence and fulfillment_evidence: short truthful public-shareable notes about exact item, price and shipping/pickup basis. Current stock is not established by a search snippet.
- public_share_allowed: true only if you have permission to share the entered information on the public GitHub repo.

```sh
python local_import.py shortlist
```

The shortlist eliminates expensive/unverifiable items and prints the conservative gross comparable price needed plus **manual** eBay search links. This is not a purchase alert.

### 3. Review exact completed sales

Use [eBay Product Research](https://www.ebay.com/sh/research) if your account is eligible, or manually review eBay completed sales. Do not use active listings, ended unsold, unknown actual accepted offers, unknown shipping, incompatible variants, used items, bulk or multi-unit listings. No automated browser extractor or private session replay. Copy only verified, publicly shareable exact sale facts into completed.csv:

- product_id: exact watchlist model/variant ID.
- source_url: individual eBay item link; listing ID is extracted from it.
- sold_date: YYYY-MM-DD; gross_usd: actual item sale price plus actual buyer-paid postage (not tax). If shipping/accepted-offer amount is unclear, omit the comp.
- condition: new; quantity: 1.
- completed, exact_match, actual_total_verified, public_share_allowed: true, only after actual review.

You can keep all verified rows locally; the importer deduplicates by listing ID, rejects conflicting records, and recalculates rolling 60/14-day counts. No sample sales are included. It also accepts TSV with the same headers through --candidates / --sales.

```sh
python local_import.py review
```

Review is local and makes no network calls. It prints only qualifying results plus reasons rows were skipped.

### 4. Publish and trigger Discord

```sh
python local_import.py publish --confirm-public
```

Run only for public-shareable evidence. The importer refuses a dirty repository, unexpected Git remote or divergent branch. It writes and commits only `sku_sales.json` (rolling completed-sale cache scoped to exact watchlist product IDs) and `local_research.json` (up to three profitable price leads). It never force-pushes or writes account credentials. GitHub Actions triggers from those file changes, applies the same checks, distinguishes confirmed stock from indexed price leads and sends profit-ranked alerts. Existing automated research uses its separate research.json file.

Alternative: `python local_import.py write --confirm-public` writes files for manual review/commit. If you use a spreadsheet, do not share it publicly; only the sanitized allowed facts should be committed. No purchases, no automatic upload of private exports. If GitHub rejects a push, fix the branch conflict through normal Git tools; don't force it.

## Discord guide

- **Profit alert:** highest estimated net profit first, then latest sales volume. Retail price is clickable; estimated landed cost, ROI, 60d/14d sold counts, actual average gross sold and conservative resale estimate are together. Four actual sold item links are included; additional comps are in the GitHub run summary.
- **CHECK STOCK:** sales-backed price lead; verify availability and actual checkout cost. An authorized retail stock signal is identified separately.
- **No qualifying deals:** missing sales evidence or inadequate margins; no purchase suggestion. This does not mean every watched product is out of stock.
- Eight-hour per-SKU alert cooldown, with re-alert after a confirmed restock/meaningful lower price, never repetitive messages simply for passing time.

## Authorized data sources

The architecture accepts expressly permitted retailer/sales JSON feeds through existing GitHub secrets. No feed credentials are installed. Shopify public catalog endpoints are not permission to poll: a store must authorize automated use, then add its approved source and exact product/variant IDs to watchlist.json. An approved new-drop catalog entry is report-only until matched sold evidence qualifies. Restricted Target/Walmart/Five Below/CVS pages are not automatically fetched.

A free API can be connected later only if its data access and permitted use are independently verified. Free tiers do not imply authorized upstream access. No paid plan or workaround is required to start the human-reviewed intake.
