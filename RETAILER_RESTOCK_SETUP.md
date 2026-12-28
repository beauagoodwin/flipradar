# FlipRadar: native retailer restock email bridge ($0)

The stock scan and sold research stay independent. This bridge is a third signal: first-party retailer emails that you explicitly subscribe to. It does not request retailer web pages, log into stores, purchase items, spend CompSniper searches, or expose email contents. **A retailer email is a cue, not verified stock, current price, shipping, seller, or a buy recommendation.**

## 1. Create one dedicated mailbox

Create one free separate Gmail account for FlipRadar. Use it for official store restock notifications. No retailer passwords, personal mailbox access or disposable accounts are needed.

## 2. Subscribe at the retailer

Sign in normally at Target.com, open each item and select **Notify me when it's back** if offered. Use the website (email) rather than the app (push). Some urgent or limited launches do not offer this button. The emails cover online availability, not local store inventory. [Target's official instructions](https://www.target.com/help/article/000063023).

- [Candy Swirl — TCIN 95271189](https://www.target.com/p/-/A-95271189)
- [Glitter & Glow — TCIN 94619824](https://www.target.com/p/-/A-94619824)
- [Wow Flake — TCIN 95256948](https://www.target.com/p/-/A-95256948)
- [Glow Nice Cube — TCIN 1012454169](https://www.target.com/p/-/A-1012454169)
- [Fuzz Ball — TCIN 94619823](https://www.target.com/p/-/A-94619823)
- [Cloud Pleaser — TCIN 94998268](https://www.target.com/p/-/A-94998268)
- [GumDrop — TCIN 1012454167](https://www.target.com/p/-/A-1012454167)

Blue Seven has an [official NeeDoh restock opt-in](https://myblueseven.com/collections/needoh). Open these and choose **Notify me when available**. The shop resets its signup list after each restock and has quantity limits. These prices are observed historical page prices, not current offers. Shipping may make them ineligible.

- [Candy Swirl ($8.99 observed)](https://myblueseven.com/products/needoh-swirl-nice-cube-max-3-per-customer-copy)
- [Color Changing Cube ($7.99 observed)](https://myblueseven.com/products/needoh-color-changing-cube)
- [Glow Nice Cube ($7.99 observed)](https://myblueseven.com/products/glow-nice-cube-nee-doh)

## 3. Connect the mailbox to GitHub (one time)

1. Open [GitHub fine-grained token creation](https://github.com/settings/personal-access-tokens/new). Name it **FlipRadar restock bridge**, choose a reasonable expiration (e.g., 90 days), and select **only** `beauagoodwin/flipradar` under repository access. Set repository permission **Actions: Read and write**; leave all other writable permissions off. Metadata read is automatic. Generate the token. Never paste it into chat, a public file, or an email.
2. Sign into the dedicated Gmail account and open [Google Apps Script](https://script.google.com/home/projects/create). Name the project **FlipRadar Restock Bridge**.
3. Replace the default Code.gs with [retailer_restock_bridge.gs](scripts/retailer_restock_bridge.gs). Save. In the editor's **Project Settings → Script Properties**, add `GITHUB_ACTIONS_TOKEN` with the token from step 1. Keep the project private.
4. In the editor select `installFlipRadar` and click **Run**. Google will ask permission to read Gmail, make external requests and create a scheduled trigger. Grant these only in the dedicated account. The script requests a Discord test using your existing GitHub webhook, then installs a five-minute trigger. No webhook is required in Google.
5. Check [FlipRadar Actions](https://github.com/beauagoodwin/flipradar/actions/workflows/monitor.yml) for the test run; ensure the Discord test actually arrives.

The script reads only recent candidate restock emails in the dedicated account, requires an approved sender domain and Gmail's aligned DMARC pass, matches a direct locked product URL and transmits **listing ID, notice date and a hashed message identifier only**. It does not follow email tracking links. Confirmed-signup emails, ambiguous multi-item emails, unknown IDs or sender failures are ignored. If the actual retailer template uses only tracking links, a different authenticated sender, or a different subject, share a redacted example **after** it arrives, with all private details removed, so the parser can be adjusted. No live incoming email template has yet been tested. You can disable the integration by deleting the trigger and revoking its token.

## 4. What happens on a real email?

- Every valid fresh cue is stored for 30 days; notices expire for actionable use after 40 minutes.
- If actual cached 14d/60d single-item demand passes, the bot computes a conservative **maximum total landed cost** (tax and shipping included) from lower-quartile observed sale prices, fees, outbound shipping and profit/ROI requirements. A separate yellow **CHECK ONLY** message can be sent once per cooldown. It does not assert stock or profit. The normal green buy-candidate alert still needs first-party stock, price and shipping verification.
- No strict demand sample = no check-only Discord alert; the normal health report shows the cue count. You may review the retailer email itself. Bundle-qualified buy alerts remain subject to exact bundle sales and verified quantity pricing.
- Both Gmail and GitHub schedules can be delayed, and GitHub accepting dispatch doesn't guarantee delivery. Neither source guarantees stock reservation.

## Other retailer integrations

Walmart's official developer onboarding is [Walmart I/O](https://www.walmart.io/onboarding). Its [terms](https://www.walmart.io/termsandcondition) restrict the affiliate API to promoting Walmart's products unless express written permission is granted. Request approval for internal, first-party product availability monitoring before using it. Similarly [Target Partners](https://partners.target.com/) offers approved partner access; do not assume a feed is approved for resale monitoring or includes real-time inventory. We have not verified a free approved Walmart, Five Below, CVS or Target bulk inventory feed for this use. Dedicated shopper accounts do not solve access restrictions.

Only add authorized data sources to `APPROVED_RETAIL_FEED_URL` / token or merchant-approved Shopify feeds. No login credential or personal session is needed.
