# FlipRadar 3.0 — demand first

No software spending, no automated purchasing. FlipRadar screens for potential affordable resale opportunities rather than sending generic restocks. No profit or sale is guaranteed.

## What qualifies

- At least **10 distinct actual completed SOLD listings in the most recent 60 calendar days**, including today, with **3 or more in the latest 14 days**. Completed-but-unsold listings, duplicate IDs, other variants, damaged/opened items, bundles, unknown accepted offers and asking prices do not count.
- Exact brand, model, size, variant, new single-unit item. Count a public eBay item ID at most once; conflicting records are discarded. Search-indexed sold results are a lower-bound sample, not a comprehensive market sales count.
- Direct retailer product-detail URL, known first-party/authorized seller and documented single-unit cost (shipping or fee-free pickup). Category, home and search pages cannot qualify. 
- Maximum $10 estimated landed cost per item, $8 minimum estimated net profit, 80% minimum ROI. $20 hypothetical test budget and one unit. These filters do not enforce cumulative spending, and the monitor never purchases anything.
- Opportunities sorted by estimated net profit, then recent completed sales, then total completed sales. Unknown demand, stock or seller is never represented as confirmed.
- **FLIP CANDIDATE** is a qualifying live/authorized stock signal plus comparable sold data. **SALES-BACKED LEAD — STOCK UNVERIFIED** is a verified comparable-sales match and indexed price with documented fulfillment cost; manually verify current checkout/availability. Both include a direct retail link, sales counts and up to four direct eBay completed-sale links (more in the run summary). Raw discovery, low-profit and insufficient-demand results do not produce opportunity alerts.
- Daily health report summarizes skipped sources and feed status. The workflow is scheduled every 10 minutes, but product page checks are at least 30 minutes apart, only for products that pass the demand gate. Restricted sources are not scraped. Catalog links are report-only. GitHub scheduling can be delayed.

## Economics

Estimated landed cost = (retailer price + inbound shipping) × 1.09. Estimated resale gross uses the lower observed quartile of **actual** gross completed-sale totals (including buyer-paid postage) with a 10% haircut. Deduct estimated variable eBay fees of 15% of gross including estimated buyer tax, fixed $0.40 fee, $0.50 packing, outbound postage (minimum $6 for discovery), and 3% reserve. The thresholds/configurable estimates are not a fee quote or a promise of a sale. Verify actual checkout, postage, fees, retailer rules, returns and taxes before buying; income tax and actual time/return costs are excluded.

## Data and access

There are 37 locked NeeDoh retailer entries in watchlist.json (25 model/variant groups); 18 direct shop listings at Schylling and Toys & Co. are eligible for conservative, permission-dependent page checks, respecting robots and blocks. The other listings are manual/authorized-feed only; no automated scraping of restricted stores. Direct checks are skipped unless sufficient completed-sale evidence is present. The existing Discord webhook remains a GitHub Actions secret. No actual sold feed is bundled or configured. A public product page is not by itself permission to automate commercial data collection.

### Free, verified manual sales input

Use [eBay Product Research](https://www.ebay.com/sh/research) or verified individual completed sale pages. Product Research can display the actual accepted-offer price; a public sold page may not. Check exact matching new, single-unit items and actual completed dates, prices and postage. In `sales.csv` add:

```csv
product_id,sale_id,sold_date,gross_usd,source_url
```

Use exact watchlist product_id, numeric eBay listing ID, YYYY-MM-DD, actual price plus buyer-paid shipping (USD, excluding buyer tax), and direct https://www.ebay.com/itm/<listing-id> link. CSV entries are user-attested actual sales; never enter unverified assumptions or private order/customer data. No sample sales have been inserted. The repo is public.

### Automated discovery (research type, stock unverified)

The daily research task searches permitted public sources for completed sale evidence, then matches actual retail product pages. It writes `research.json` only when a meaningful new candidate passes the criteria. GitHub Actions independently validates the structure, listing IDs, dates, price, volume and arithmetic; it does not independently re-fetch or authenticate research observations. If the task cannot obtain evidence or GitHub authorization, it cannot send a qualifying Discord lead. No category or search links can pass the direct product route guard.

`research.json` requires `schema_version: 3`, `checked_at` (ISO datetime with timezone) and `items`. Each item requires stable exact `product_id`, `name`, `retailer`, direct `url`, `evidence` for exact product and price, `fulfillment_evidence` for actual single-item shipping/pickup cost, numeric `retail_price`, `inbound`, `outbound`, `currency: "USD"`, `seller_verified: true`, `seller_type: "first_party"`, `seller_name` equal to the retailer, and `sales`. Each sale includes the CSV fields plus `verified: true`, `exact_match: true`, `condition: "new"`, `quantity: 1`, `completed: true`, `currency: "USD"`, `gross_includes_shipping: true`. Those flags require evidence, not guesses. Findings expire after 36 hours. Same-product leads are deduplicated; a price reduction of at least 12% or a confirmed restock can trigger a fresh alert after an eight-hour per-SKU cooldown. The empty research file is intentional until matching actual data exists.

### Optional approved retail and sales feeds

Configure only provider-authorized HTTPS endpoints via Actions secrets `APPROVED_RETAIL_FEED_URL`, `APPROVED_RETAIL_FEED_TOKEN`, `APPROVED_SALES_FEED_URL`, and `APPROVED_SALES_FEED_TOKEN`. No redirects or paid providers assumed. Endpoints return a top-level `items` array. Retail rows require `listing_id`, `product_id`, exact watchlist `url`, `currency: "USD"`, `observed_at` with timezone, `seller_verified: true`, `ships_to_us: true`, `stock: "in_stock"` or `"unavailable"`, and positive `price` for in-stock. Observations older than 40 minutes are ignored. Sale rows use CSV fields plus the verified new, single-item completed-sale and gross shipping flags. Provider must independently match exact products and actual prices; search/Browse API asking prices are not sold data. No feed is connected by default.

## Operation

GitHub **Actions → FlipRadar → Run workflow**, select scan, health or test-alert. Read the run summary for the demand threshold and stock state. Health reports are separate from opportunities. Cache eviction may repeat alerts. GitHub Actions may delay scheduled runs; if making the repo private, check usage costs first.

Python 3.10+ (standard library only): `python3 -m unittest discover -s tests -v` and `python3 monitor.py --dry-run`. Never commit webhook/API credentials or private customer data. No bypassing retailer controls, paid tools, automatic checkout, or false sold comps.

## SKU monitor and local intake

`watchlist.json` is the authoritative exact retailer listing inventory: retailer-specific ID type and ID (TCIN/item ID/slug), model/variant product_id, expected first-party seller, direct URL, access type, and cost assumptions. Do not treat a slug as a verified manufacturer SKU. Brand and junk/multipack filters are enforced. First-party partner feed rows must include matching `retailer_item_id`, `seller_type: "first_party"`, `seller_name` matching retailer, `single_unit: true`, matching branded `title`, and documented numeric `shipping_usd` (for in-stock). No marketplace seller or unverified shipping signal qualifies.

Shopify watcher: configure only storefronts that expressly permit automated commercial catalog access. No approved Shopify source is currently configured. A source requires enabled, permission_confirmed, first_party_verified true, permission_ref (authorization evidence), retailer, currency USD, and exact HTTPS /products.json URL. It respects robots, blocks and a 30-minute interval. New variants are report-only until exact IDs/variant ID are locked, first-party storefront confirmed and actual completed-sale evidence qualifies. For a known Shopify product use access "shopify", exact numeric retailer_item_id and variant_id and exact /products/handle?variant=ID URL. Do not assume a public endpoint is automation permission.

[Local zero-cost sales intake guide](LOCAL_IMPORT.md). It imports user-reviewed public-shareable CSV/TSV, prefilters cost, maintains a rolling 60-day SKU cache, and publishes a separate research file so the daily task cannot overwrite it. GitHub Actions revalidates all signals. No account cookies, browser scraping or private endpoint replay.

## CompSniper: automated sold research (free Basic plan only)

The separate **CompSniper sold research** Actions workflow runs daily at 13:17 UTC
(7:17 AM Central Standard Time / 8:17 AM Central Daylight Time), and may also be
run manually. It reads the repository secret `COMPSNIPER_API_KEY`; never put
credentials in JSON, code, browser scripts, commits or logs. On its first
successful run it tests Nintendo Switch OLED and prints only the median and
sample size. Subsequent runs rotate exact watchlist model searches. A durable
reservation is committed before searches begin: at most three searches per
UTC day, 90 in any 31-day period, and the worker stops when fewer than 11 free
monthly requests remain. It also checks the account's Basic plan and remaining
allowance before searching. No paid plan or credit purchase is configured.
The initial smoke test consumes one search; reruns obey the same ledger.

Each search retrieves at most 240 completed listings and locally filters
model, variant, quantity, condition, date, currency, exact item ID and actual
paid price. Pending accepted Best Offers, uncertain shipping, multi-variant
choices, ambiguous packs and nonmatching titles are excluded. Only explicit
free-shipping sales enter the current gross-price sample; this is intentionally
conservative. Automated title matching is not authentication of physical
products. A single listing ID is counted once. Bundle records require an
explicit quantity 2–6 and sealed/unopened package wording. Known ambiguous
factory multipacks are excluded from bundle matching. No sole reliance on
aggregate search totals. Completed transactions are a sampled lower bound.

`compsniper_sales.json` stores only matched public sale facts; no raw response,
buyer or seller account details, or secrets. The regular stock scanner reuses
these records for 60-day/14-day demand, without spending API quota. Data from
different sources is deduplicated, and bundle sales cannot count as singles.
The normal scanner can also combine these comps with freshly reviewed
retailer/bundle cost observations. A bundle with demand but without verified
quantity-specific fulfillment cost appears in the run summary, not as a buy
alert. The existing strict profit/ROI and seller gates remain unchanged.
The workflow needs permission to commit quota reservations; if a push fails
before the API fetch, no queries are issued. Never reset the quota ledger.
