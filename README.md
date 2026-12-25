# FlipRadar

A lightweight, low-cost collectible restock and eBay resale research monitor. This first version prioritizes NeeDoh / fidget toys, inexpensive Squishmallows and discounted Jellycat items. No Pokémon or automatic purchases.

## Start here

1. In **Settings → Secrets and variables → Actions**, add a repository secret named `DISCORD_WEBHOOK_URL`. Do **not** commit or expose the webhook.
2. In **Actions → FlipRadar → Run workflow**, choose `test-alert` first. A successful run sends a clearly labeled test message to Discord.
3. Run again with `scan`. Open the workflow run summary for stock results, including unknown or blocked sources. Scheduled scans run near minutes 7 and 37 each hour (GitHub scheduling may be delayed).
4. Verify the source's automated-access terms and the site's checkout, shipping, variant and purchase limits. Remove or disable any URL where automated monitoring is not permitted. Respect retailer restrictions.

## What alerts mean

- **RESTOCK — RESEARCH ONLY:** a matching structured retail offer appears in stock within the price/cost ceiling. No reliable sold-price comparison is yet available. The alert includes the minimum comparable selling price necessary, a retail link and an eBay completed-sales link. It is **not** a recommendation to buy.
- **FLIP CANDIDATE:** at least five recent matching completed sales have been supplied and the conservative estimated net profit and ROI meet both thresholds. It is still not a guaranteed sale, not a guaranteed profit and not auto-checkout.
- Unknown stock is never treated as in stock. Blocked or ambiguous pages are skipped; the monitor does not bypass retailer blocks or CAPTCHA. It checks robots.txt, staggers requests, uses public structured data and does not scrape eBay sold listings.

## Starter products and estimated costs

The initial watchlist consists of official product links for NeeDoh Nice Cube, Nice Cube Swirl, Nice Berg, Gumdrop, Dream Drop; Squishmallows Dmitri wolf clip; and Jellycat Amuseables Black Hole Bag Charm (discount-only research). Schylling has previously reported that online orders were temporarily paused; the monitor treats that banner as unavailable rather than trusting the Add to Cart markup. Product links were identified from the official retailer product pages on December 24, 2026; stock, price and structured markup have **not** been verified live by the deployed monitor yet.

Edit `config.json` to add an exact product, official retail URL, model-specific eBay search, max shelf price, estimated per-unit inbound shipping and outbound postage. Current defaults: $100 test budget, $25 maximum landed cost, $8 minimum net profit, 50% minimum ROI, five comparable unique completed sales within seven days, maximum three units for one hypothetical product. These are **filters**, not cumulative spending enforcement. Estimate actual inbound shipping per order and taxes before buying. An unknown price or ambiguous marketplace seller is not a trustworthy listing.

## Supply actual eBay sold comps

Open the completed listings link in a notification, or use [eBay Product Research](https://www.ebay.com/sh/research). Review **exact item/size/variant, new condition, genuine, same quantity**, not mixed lots or asking prices. Add each matching completed sale to `sales.csv` as:

```csv
product_id,sale_id,sold_date,gross_usd,source_url
```

Use the stable listing ID, date in YYYY-MM-DD, actual USD price **including buyer-paid postage but excluding buyer tax**, and direct eBay listing URL. Do not estimate accepted offers when their true sold price is unavailable. The file starts empty rather than inventing sales. Because the repository is public, do not put private customer data, your own order IDs or financial details in it; only public comparable listing IDs and prices. Automatic sold-price ingestion and viral trend discovery are future integrations requiring authorized data access.

The model uses the lower quartile observed gross comp, then a 10% haircut; estimates purchase tax, inbound/outbound shipping, packing, 15% variable eBay fee (including estimated buyer tax), fixed $0.40 fee and a 3% reserve. These are configurable planning assumptions, not actual eBay fee quotes. It does not calculate income tax, actual return/refund losses or time spent.

## Local use

Python 3.10+ (standard library only):
```sh
python3 -m unittest discover -s tests -v
python3 monitor.py --dry-run
python3 monitor.py
```
To test Discord locally, set the webhook as an environment variable securely, then run `python3 monitor.py --test-alert`. Never place secrets in tracked files. `report.md` and `report.json` are generated locally; the Actions run summary contains the latest scan. Last-sent alerts are cached per run; an out-of-stock observation resets the alert. Cache eviction can occasionally cause repeat alerts.

## Limits

Scheduled jobs are best-effort, not instant. Some stores deny automated access or provide stock only with JavaScript or regional controls; those are unknown, not an opportunity. If this repo becomes private, check Actions billing quotas or slow down scheduling before enabling paid usage. Never purchase based solely on an alert. Do not use automated checkout, impose no fake accounts, and honor retailer limits. The only network requests are to configured public retail URLs, their robots policies, and the Discord webhook.

Sources: [Schylling official NeeDoh](https://schylling.com/needoh/), [Jazwares](https://shop.jazwares.com/), [Jellycat](https://us.jellycat.com/), [GitHub Actions schedules](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax), [Discord webhook docs](https://docs.discord.com/developers/resources/webhook).
