# FlipRadar 2.0

A low-cost collectible restock and resale research monitor, focused on NeeDoh, mystery squish toys, Squishmallows, Calico Critters and other affordable collectibles. No automatic purchases.

## Quick start

- Keep the existing **DISCORD_WEBHOOK_URL** repository secret; never commit or expose it.
- Open **Actions → FlipRadar → Run workflow**. Choose `test-alert` to test Discord, `health` for a forced scan and health summary, or `scan` for a fresh scan.
- GitHub Actions wakes around minutes 4, 14, 24, 34, 44 and 54 each hour. Direct product checks are normally spaced at least 30 minutes apart; a blocked host cools down for 12 hours. Scheduling is best-effort and may be delayed.
- The run summary includes each listing, its availability, cost estimates, and diagnostic reason. A Discord health report arrives after initial deployment and daily after 9 AM Central when a run succeeds.

## Retail coverage

40 listing entries, associated with exact product groups across retailers. 22 direct public product-page entries at Schylling and Toys & Co. are eligible for conservative structured-data checks, subject to permission, robots.txt and host availability. Confirm automated-access permission before continuing to use any source; disable a source if permission is unclear. The other 18 entries are research/manual links or candidates for an authorized data feed, **not** automatically scraped.

Manual links include Five Below, Macy's, Walmart, Target, Learning Express, Rainbow Resource, Jazwares and Jellycat, plus a Barnes & Noble category link. Retailer restrictions, independent franchise policies and shipping requirements vary. No access-control bypass, proxy evasion, CAPTCHA solving, automated checkout or fake accounts. A blocked, ambiguous or stale observation is unknown. A storefront showing stock is not a guarantee of fulfillment.

## Discord alerts

- **RESTOCK — RESEARCH ONLY:** matching in-stock retail offer within the cost ceiling, without enough completed-sale data. Includes the minimum comparable selling price needed and an eBay completed-listings link.
- **FLIP CANDIDATE:** at least five recent, matching completed sales and estimated net profit and ROI meet both thresholds. Verify before purchasing; no guaranteed profit.
- **Discovery research (not verified stock):** public search findings saved to `research.json`. They are leads, never confirmed availability or resale value. An updated fresh research digest is sent only when its contents change. For the supported catalogs, the scan also lists newly discovered product links for manual review; it never automatically adds them to the active watchlist.
- **Monitor health:** results per retailer and whether feeds are connected. Unknown is not out of stock or in stock.

Matching items at different stores are grouped so the cheapest qualifying offer wins. Repeated alerts are suppressed unless stock is confirmed unavailable and returns, a research candidate becomes qualified, or landed cost falls at least 12%. Cache eviction can occasionally cause repeat alerts.

## Budget guardrails

Defaults: $100 hypothetical test budget, $25 maximum estimated landed cost, $8 minimum estimated net profit, 50% minimum ROI, five unique completed sales within seven days, maximum three units per hypothetical product. These are filters, not actual cumulative spending enforcement. The program never purchases anything.

Estimates use lower-quartile observed gross completed-sale price with a 10% haircut, inbound shipping and purchase tax, outbound shipping, packing, 15% variable selling fee (including estimated buyer tax), $0.40 fixed fee and 3% reserve. These are configurable planning assumptions, not fee quotes. Verify actual shipping, fees, variant, condition, seller and purchase limits. No income tax or actual returns/time costs are included.

## Actual completed eBay sales

Open the completed listings link or [eBay Product Research](https://www.ebay.com/sh/research). Record exact same item, size and variant, new genuine single-unit products, actual completed prices (not asking prices or unknown accepted offers). Add to `sales.csv`:

```csv
product_id,sale_id,sold_date,gross_usd,source_url
```

Use stable matching listing IDs, YYYY-MM-DD, USD gross sale price including buyer-paid shipping but excluding buyer tax, and an eBay listing URL. The public repo starts with zero comps; do not enter personal order/customer information. eBay's Marketplace Insights access is limited; Browse API is not a sold-price source. The monitor does not scrape eBay.

## Optional approved feeds

For a retailer/partner data provider that expressly authorizes your use, add Actions secrets `APPROVED_RETAIL_FEED_URL` and (if required) `APPROVED_RETAIL_FEED_TOKEN`. For authorized actual completed-sale data, use `APPROVED_SALES_FEED_URL` and `APPROVED_SALES_FEED_TOKEN`. These must be HTTPS JSON endpoints, no redirects. No feed is bundled or paid for. Tokens and endpoints are never printed. The provider or your authorized integration must return a top-level `items` list.

Retail rows must contain: `listing_id` (exact config ID), `product_id`, exact `url` from config, `currency: "USD"`, ISO timestamp with timezone `observed_at`, `seller_verified: true`, `ships_to_us: true`, `stock: "in_stock"` or `"unavailable"`, and positive numeric `price` for in-stock. Signals older than 40 minutes, ambiguous sellers, conflicting prices or missing required fields fail closed.

Sale rows use the CSV fields plus `verified: true`, `condition: "new"`, `quantity: 1`, `completed: true`, `currency: "USD"`, `gross_includes_shipping: true`. Only verified exact completed-sale inputs count; no automatic sold-price provider currently configured.

Research JSON uses `checked_at` (ISO timezone timestamp) and `items` of `name`, `retailer`, public HTTPS `url`, and short `evidence`. Findings expire after 36 hours and do not feed stock decisions.

## Local development

Python 3.10+; standard library only.

```sh
python3 -m unittest discover -s tests -v
python3 monitor.py --dry-run
python3 monitor.py --test-alert
```

Dry run does not send messages or change notification state, but writes report.json and report.md. Only tracked configuration, research and source files belong on GitHub. Keep all API credentials and Discord webhook out of source control. If the repository becomes private, check GitHub Actions usage and costs before running frequently.

See [GitHub Actions scheduling](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax), [eBay API access](https://developer.ebay.com/), and the applicable retailer terms. A public product page is not by itself permission to automate commercial data collection.
