# Bargainnotificator: full reference

**English** · [Polski](USER_GUIDE.pl.md) · [Back to the README](../README.md)

A bot that watches second-hand marketplaces for underpriced PC parts and sends an alert to Discord within minutes of a listing going live.

It checks **OLX** and **Allegro Lokalnie** (Polish classifieds) and, optionally, **eBay** listings from across Europe that ship to Poland. When a listing is cheaper than the same part bought new in a shop, it posts a Discord message with the link, the price, and how much you would save. Listings below the typical used price get an **@everyone** ping. You decide whether to buy.

Runs on Windows with Python 3.10+ (double-click `start.bat`), or in a container: Docker Compose or a local Kubernetes cluster (kind), with Prometheus metrics and a Grafana dashboard. Running it in Azure is optional.

## Highlights

- **Recognises around 900 products in 8 categories** (GPUs, CPUs, RAM, motherboards, drives, PSUs, cases, coolers) from messy listing titles. It handles spacing and spelling variants (`NH-D15`, `NHD15`, `NH D15`), tells a 2×16 GB kit from a single 16 GB stick, and filters out broken items, empty boxes and "wanted" posts.
- **Values bundles and complete PCs.** It finds the individual parts in a listing like "Ryzen 5 3600 + B450 + 16GB" and compares the asking price with the sum of what those parts are worth.
- **Learns market prices from the listings it sees.** The typical used price is a time-weighted median (30-day half-life, 90-day window) with outliers removed. With few data points it is pulled towards a seed price, similar to a Bayesian average.
- **Checks shop prices against the used market.** A "new" price that is implausibly high or lower than the used market is not used as the alert threshold.
- **Calculates the real cost of eBay purchases:** item, shipping to Poland, currency conversion at the NBP (Polish central bank) rate plus a margin, import VAT and a customs-handling fee for shipments from outside the EU.
- **Flags likely scams:** requests to move to WhatsApp or Telegram, prepayment requests, and very cheap offers from brand-new accounts.
- **Keeps request rates low and adaptive:** each site has its own rate limit with randomised pauses and exponential back-off on 403/429/503 responses. Hot categories are polled more often, and the bot slows down at night.
- **Runs without supervision:** atomic state writes, hot reload of the product lists, rotating logs, Discord warnings when a site has been unreachable for 15 minutes, and a weekly report of models that appear often but aren't on the lists.
- **42 offline unit tests** covering matching, pricing, PC valuation, scheduling and page parsing.
- **Deployable and observable:** Docker image (non-root, read-only filesystem), Kubernetes manifests with health probes and a persistent volume (run locally in kind), Prometheus metrics and alert rules, a Grafana dashboard, an optional low-cost Azure deployment as code (Bicep: Container Apps, Key Vault, Azure Files, managed identity) and GitHub Actions for CI and deployment.

## How it works

```
 every 30 s: next category from the scheduler (GPU / CPU / RAM / PCs polled 3x more often)
        │
        ▼
 fetch the newest listings of that category ──► OLX · Allegro Lokalnie · eBay Browse API
        │                                         (per-site rate limit + back-off)
        ▼
 parse → drop already seen, stale (> 2 h), damaged, duplicate series from one seller
        │
        ▼
 match each listing to the most specific product row
   ├─ single part        → compare with the new-in-shop price / learned used price
   ├─ bundle of parts    → compare with the sum of the parts' thresholds
   └─ complete PC        → parse title + spec lines from the description, sum the parts
        │
        ▼
 Discord embed: savings, deal tier 🔥 / 🟢 / ⚪, seller info, shipping, scam warnings
        │
        ▼
 record the price in historia_cen.csv → used prices and thresholds are recalculated every 5 min
```

### Code layout

| Module | Responsibility |
|---|---|
| [main.py](../main.py) | configuration, category scheduler, main loop, deduplication, alert decisions |
| [scrapers.py](../scrapers.py) | fetching and parsing OLX and Allegro Lokalnie listing pages, shop prices (morele.net, skapiec.pl) |
| [ebay.py](../ebay.py) | eBay Browse API client (OAuth), landed cost in PLN, daily quota |
| [http_client.py](../http_client.py) | per-host rate limiting and exponential back-off |
| [items.py](../items.py) | loading product CSVs, keyword matching (`keyword_regex`) |
| [bundles.py](../bundles.py) | recognising bundles and complete PCs, valuing them |
| [prices.py](../prices.py) | learned used prices, alert thresholds, new-price validation |
| [discord_webhook.py](../discord_webhook.py) | building and sending Discord embeds |
| [report.py](../report.py) | weekly report of unmatched models |
| [categories.py](../categories.py) | category IDs, their Polish display names and old names still accepted |
| [metrics.py](../metrics.py) | Prometheus metrics and the `/healthz` endpoint |
| [storage.py](../storage.py) | file locations (local or container volume) and atomic writes |
| [update_prices.py](../update_prices.py) | offline tool that computes seed prices from current listings and shop prices |
| [tests/](../tests/) | unit tests |
| [Dockerfile](../Dockerfile), [compose.yaml](../compose.yaml) | container image; local stack with Prometheus and Grafana |
| [deploy/](../deploy/) | Kubernetes manifests, local cluster scripts, monitoring config and dashboard, optional Azure template and deploy script |
| [.github/workflows/](../.github/workflows/) | CI (tests, image build, manifest validation) and deployment to Azure |

Code, files and folders are named in English. The CSV columns, `config.ini` keys, console output and Discord messages are in Polish, because the bot's users are Polish; they are quoted as-is below. Category files and settings from before the rename (e.g. `kategorie`, `procesor`) are still accepted.

## Quick start

1. Clone the repository (or **Code → Download ZIP**).
2. Run `start.bat`. On the first run it creates `config.ini` from [config.example.ini](../config.example.ini) and opens it in Notepad.
3. Set `webhook_url` in `config.ini`. In Discord: **Channel settings → Integrations → Webhooks → New webhook → Copy webhook URL**.
   For @everyone to actually ping people, the webhook needs the **Mention @everyone, @here and All Roles** permission on that channel. Without it, the message only contains the plain text "@everyone".
4. Run `start.bat` again. The bot runs until you close the window or press Ctrl+C.

The product lists in `categories/` come filled in with prices and work out of the box. `config.ini` is git-ignored because it holds your webhook URL. All other options have defaults, so an older `config.ini` keeps working after an update.

## Product lists

Each category is a CSV file in `categories/`: `cpu`, `motherboard`, `ram`, `gpu`, `drives`, `psu`, `case`, `cooling`. Complete PCs (`pcs`) have no file of their own.

- `gpu.csv` has 73 models from all vendors (GTX 16, RTX 20–50, RX 5000–9000, Intel Arc), with a separate row for each memory variant (e.g. RTX 3060 12 GB and 8 GB).
- The other files have about 110–130 popular products each. Every RAM and drive capacity is its own row. There are also **generic rows** such as "RAM DDR4 16GB (dowolny)" or "SSD 1TB (dowolny)" for listings that don't name a brand.
- Old parts are **deliberately left out**: Ryzen 1000/2000, Intel 6th–8th gen, GPUs older than GTX 16, DDR4 at 2666 MHz or slower, and PSUs released before 2018.

All rows are enabled (`aktywny = tak`). Set `nie` to disable a row. Changes are picked up automatically when a file is saved, without a restart. To add a category, add a CSV with the same headers. The separator is `;`. Files can be edited in Excel and saved as "CSV UTF-8" or plain "CSV".

| Column | Meaning |
|---|---|
| `aktywny` | `tak` / `nie`: enable or disable the row |
| `podkategoria` | `gpu.csv` only: the card model shared by memory variants, e.g. "RTX 3060". Shown in alerts |
| `nazwa` | display name used in alerts |
| `serwis` | `olx`, `allegro`, `ebay` or `oba` (= all sites; eBay only with API keys). Only needed when `szukaj` is a phrase. For a link, the site is detected automatically |
| `szukaj` | a search phrase (e.g. `rtx 3060`) **or** an OLX or Allegro Lokalnie search URL. The phrase is used by `update_prices`. A row with a URL is fetched separately using that URL |
| `cena_min`, `cena_max` | price band in PLN. `cena_min` = 25% of the typical used price (filters out empty boxes, 1 PLN auctions and fake prices). `cena_max` = **the new-in-shop price**, or, if that is missing or unreliable, the typical used price − 30%. Recalculated automatically |
| `wymagane_slowa` | comma-separated keywords. The title must contain **all** of them |
| `wykluczone_slowa` | comma-separated keywords. A title containing **any** of them is skipped |
| `cena_nowego`, `zrodlo_ceny_nowego`, `data_ceny_nowego` | cheapest new price in a shop, which shop, and the date it was checked (empty = discontinued). A price that is not used as a threshold (see [New-price validation](#new-price-validation)) is marked "odrzucona: …" (rejected) or "podejrzana: …" (suspicious) |
| `zrodlo_szacunku` | where `szacowana_cena` came from, e.g. "ogłoszenia (12)" = 12 listings |
| `szacowana_cena` | estimated used value (what you could resell it for). The seed for the learned price |
| `marza` | (`szacowana_cena` − `cena_max`) / `szacowana_cena`: the share of the resale price you keep when buying at the maximum price. Negative = a loss |

A new row without any prices sends no alerts, but the bot collects prices for it and starts alerting after 3 listings. To get there faster, run `update_prices_test.bat --only-new`, then `update_prices.bat --site olx --only-new`.

### Scheduling

Every 30 seconds (`co_ile_sekund_kolejna_kategoria`) the bot checks one category. **PCs, GPUs, CPUs and RAM** are checked 3 times more often than the others (`czesciej_sprawdzane`, `ile_razy_czesciej`), so each of them comes up roughly every 2.8 minutes. Among the remaining categories, those that get the most new listings go first, but none waits longer than 15 minutes (`max_przerwa_kategorii_minut`). The first step after startup is always complete PCs.

For each category, the bot downloads **one page of the newest listings in that marketplace category** (e.g. OLX → Graphics cards) and matches every listing against all rows locally. A category therefore costs 2 requests (OLX and Allegro Lokalnie), however many products it has. Allegro Lokalnie has no separate drives category, so all PC components are fetched there.

- One listing produces **one alert**. If it matches several rows (e.g. the generic "RAM DDR5 32GB" and a specific model), the most specific row wins (the one with the most required keywords).
- A seller posting the same listing several times (e.g. a shop with 8 identical ads) triggers one alert.
- Listings marked as **damaged** are skipped, and so are titles containing phrases such as "nie działa" (not working), "niesprawny" (faulty) or "samo pudełko" (box only).
- On OLX and eBay, listings created more than 2 hours ago are skipped (`olx_max_wiek_oferty_minut`). This catches old ads that were refreshed or promoted to the top. Allegro Lokalnie doesn't expose a creation date, so there the bot alerts only about listings it hasn't seen before.

### Keyword matching

Keywords match the **start of a word** in the title, ignoring case and Polish diacritics: `12` matches "12GB" and `uszkodzon` matches "Uszkodzona". Other words in the title don't matter.

The regex (`keyword_regex` in [items.py](../items.py)) tolerates different spellings:

- spaces, hyphens and dots between parts are optional: `nh-d15` matches "NH-D15", "NHD15" and "NH D15", and `b550m-a` matches "B550MA"
- a model number of 3+ digits may be glued to its series: `3060` matches "RTX3060"
- a suffix may be glued to the number: the excluded word `ti` catches "3060Ti"
- `16gb` does **not** match "2x16GB" (that's a different kit), and `x570-a` does not match "X570 Aorus"
- **short letter-only words (up to 3 letters) must be whole words**: `pc` doesn't match "PCIe", `ti` doesn't match "Titanium", `pro` doesn't match "procesor"
- **a word ending in `!` must be a whole word**: `komputer!` matches "Komputer gamingowy" but not "obudowa komputerowa"

The bot also checks:

- **total RAM kit capacity**: "64GB (2 x 32GB)" is not a 32 GB row, and "2x16GB" matches a 32 GB row
- **OLX listing attributes** when the seller filled them in: total capacity and type of RAM, SO-DIMM (laptop memory), drive type and capacity (external drives are skipped), GPU memory when the title doesn't say

### Bundles

When a title looks like several items ("Ryzen 5 3600 + B450 Tomahawk + 16GB", "zestaw…" = set, "… z płytą …" = with a motherboard) and parts from **at least 2 categories** are recognised, they are valued together:

- an alert is sent when the bundle price is below the **sum of the parts' `cena_max`** and above the sum of their `cena_min`
- the alert shows how much cheaper the bundle is than buying the parts separately, the recognised parts, and a comparison with their combined used value
- unrecognised parts are not counted, so the real discount is even larger
- titles that only mention a second item ("cooler **for** Ryzen 5 3600", "motherboard **supports** Ryzen 5000") are not treated as bundles

### Complete PCs

The "Desktop computers" category (OLX, Allegro Lokalnie, eBay) has no CSV of its own. The bot looks for parts from all categories in the listing and adds up their value, as for bundles:

- alert when the PC price is below the **sum of the recognised parts' thresholds** (and at or above the sum of their `cena_min`)
- at least 2 parts are required, including a CPU or a GPU
- the **title** comes first. From the description (OLX only), only **spec lines** are used, such as "Procesor: Ryzen 5 5600", "- RTX 3060 12GB" or a short "SSD 1TB". Sentences like "selling because I bought a faster one with an RTX 2080 Ti" are ignored
- a GPU or CPU from the description counts only if the title doesn't name a different one
- the words of a part name must be **close together**: "Ryzen 7 7800 X3D / RX 9070 XT" is not an RX 7800 XT, and "SSD 256 GB + HDD 2TB" is not a 2 TB SSD
- parts are cross-checked with **OLX attributes**: CPU family (e.g. "Intel Core i5" rules out Ryzen), "integrated" graphics, RAM type and amount, drive type
- PC listings rarely name the RAM or drive brand, so there are **generic parts**: RAM ("16GB DDR4", "16GB RAM"; RAM with no type counts as DDR4) and drives ("SSD 1TB", "512GB NVMe", "HDD 1TB"), valued at the median of rows with that capacity and type
- a CPU can be named by model alone ("5800X3D", "12400F"). A bare number ("3600") must come with "Ryzen", otherwise it would match 3600 MHz RAM
- a case, PSU or cooler without a specific model is not counted, so the PC is effectively even cheaper

## Discord alerts

- At the top, in large type: **how much cheaper than new**, e.g. "🟢 540 zł taniej (−45%) niż nowy" (540 PLN cheaper than new, −45%). If there is no reliable new price, the comparison is with the typical used price.
- Deal tier, based on the typical used price (emoji and embed colour):
  - 🔥 **steal**: at most 80% of the typical used price (`okazja_procent_uzywanej`)
  - 🟢 **good**: at most the typical used price
  - ⚪ **regular**: cheaper than new, but above the typical used price
- **@everyone** is used only for 🔥 and 🟢. It is never used for auctions (the price will still go up) or for listings priced above the shop price (also when the shop price is suspicious). Other alerts arrive silently.
- Listing price, new price (shop and check date), typical used price (and its source, e.g. "from 12 listings in the last 30 days"), and the difference.
- Seller: business or private, and account age (OLX); seller rating (eBay).
- OLX shipping (available, from how much), "negotiable", auction (Allegro Lokalnie).
- 🚩 **warning**: a request to move off the platform (WhatsApp, Telegram, e-mail) or to prepay, or a price more than 50% below typical from an account less than 30 days old. These are common signs of fraud.

Other messages (never with @everyone):

- ⚠️ when a site has been failing for more than 15 minutes (blocked, page changed, eBay quota), and ✅ when it recovers (`ostrzezenia_o_awariach`)
- 📋 once a week (after 10:00) a **report of missing models**: models that often appear in listings but match no row (old parts excluded). Details and sample listings are in `raport_brakujacych.txt` (`raport_brakujacych_modeli`)

## Learned prices

The bot records the price of every **fresh listing** matched to a row in `historia_cen.csv`. It skips damaged items, bundles, PCs, eBay listings (the reference is the Polish market) and repeats (the same listing or a series from one seller). It also skips prices below 30% or above 300% of the current typical price (boxes, multiple units, typos).

The typical used price is:

1. the **median of used-item prices from the last 90 days**, where newer listings weigh more (a 30-day-old listing counts half as much as a fresh one), after removing outliers (below half or above twice the median). Listings marked "new" (usually shops) are ignored.
2. with only a few listings, it is pulled towards the seed price from the CSV, which counts as 5 listings:

   `typical = (sum_of_weights × median + 5 × seed_price) / (sum_of_weights + 5)`
3. for RAM and drives, the seed price is also adjusted using **similar items** (RAM of the same type and capacity, e.g. all DDR4 16 GB; drives of the same type and capacity).

Prices and thresholds (`cena_min`, `cena_max`) are recalculated every 5 minutes. The CSV files are never modified by the bot. It always starts from them, so prices can't drift away over time. Once an hour, the bot writes `ceny_z_ofert.csv`, which shows in Excel what it has learned (seed price, current price, number of listings, thresholds).

### New-price validation

The shop price is **not used as a threshold** when it is:

- **more than 3× the typical used price** (leftover stock at an absurd price, a multi-pack, the wrong product), or
- **below the typical used price** (by more than 10% with at least 5 listings, or by more than 40% with at least 3). This usually means the price is out of date, wrong (e.g. an RTX 5080 "new" for 2,899 PLN while listings start at 5,830 PLN), or for a different, cheaper product.

In those cases the threshold is the typical used price − 30%. The alert still shows the shop price with an explanation, and listings above it get no @everyone.

If a shop blocks requests during `update_prices_test.bat`, the item keeps its previous price (and its check date) instead of falling back to the launch price.

## Seed prices (`update_prices`)

| Script | What it does |
|---|---|
| `update_prices.bat` | computes the **median of current listings** on OLX and Allegro Lokalnie (folder `categories`): used items only, no damaged ones, with the same matching as the bot. Drops outliers (below 50% or above 200% of the median). Recalculates `szacowana_cena`, `cena_min`, `cena_max` and `marza`, and copies new prices from `categories_test`. Options: `--category gpu` (one category), `--site olx` (OLX only; Allegro Lokalnie often blocks), `--only-new` (only rows without a price) |
| `update_prices_test.bat` | the same for the `categories_test` folder, but **formula-based** (see below). It also fetches new prices from shops. Afterwards, `update_prices.bat --new-prices` copies those prices to `categories` and recalculates thresholds in a few seconds, without downloading listings |
| `recalc_margins.bat` | after editing `cena_max` or `szacowana_cena` by hand, recalculates only `marza` |

If there are fewer than 3 listings, the fallback price comes from, in order:

1. the whole model (e.g. both RTX 3060 variants),
2. similar items: RAM of the same type and capacity, or drives of the same type and capacity; failing that, price per GB (RAM) or per TB (drives),
3. new price × the typical used-to-new ratio in that category (median over items that have both prices).

`zrodlo_szacunku` shows which source was used. Close the CSV files in Excel before running, otherwise they can't be saved.

### Formula-based folder `categories_test`

Same products, but the estimated used price comes from a depreciation formula instead of listings:

- **still sold in shops**: the lower of
  - `cena_nowego`: the cheapest offer on **morele.net** or **skapiec.pl** (a price comparison site that also covers x-kom and many other shops)
  - `cena_premierowa` × (1 − annual_drop) ^ years since launch, capped at 4 years

  multiplied by (1 − initial_drop). Taking the lower value protects against inflated prices of old models still sitting in shops.
- **discontinued**: `cena_premierowa` × (1 − initial_drop) × (1 − annual_drop) ^ years since launch

If one shop blocks requests, the script uses the other. Offers far below 40% of the launch price are rejected, because they are usually accessories. Ceneo, x-kom (directly), Media Expert, Komputronik and RTV Euro AGD block automated requests or render prices only in the browser, so they are not used.

Each category has its own depreciation rate in [depreciation.ini](../depreciation.ini) (e.g. CPUs lose value more slowly than drives and PSUs). Extra columns: `rok_premiery` (launch year), `cena_premierowa` (launch price). To run the bot on these prices, set `folder_kategorii = categories_test` in `config.ini`.

## eBay

eBay is queried through the **official Browse API**, which needs free keys:

1. Create an account at [developer.ebay.com](https://developer.ebay.com) (a regular eBay account works).
2. **Application Keys** → create **Production** keys.
3. In `config.ini`, section `[ebay]`, set `client_id` (App ID) and `client_secret` (Cert ID). Like the webhook, the keys stay out of the repository.

How it works:

- each step fetches one page (200 items) of the newest listings in the eBay category, shipping to Poland, new and used, **Buy It Now** only (auction prices are misleadingly low). Drives use two categories (SSD and HDD).
- the marketplace rotates every step: EBAY_DE → EBAY_GB → EBAY_FR → … (`rynki` in `config.ini`). A listing visible on several marketplaces is reported once.
- only items located in European countries are considered.
- **price = what you actually pay**: item + cheapest shipping to Poland, converted to PLN at the NBP average rate + 2% (`marza_kursowa_procent`). For shipments from **outside the EU** (e.g. the UK, Switzerland, Norway), **23% import VAT** is added (`vat_importowy_procent`), plus a carrier customs fee for parcels over 150 EUR (`oplata_za_odprawe_zl`, 30 PLN by default). Listings without a shipping cost are skipped. The alert also shows the amount in the seller's currency and the added fees.
- titles are in German, English, etc., so phrases like "defekt", "for parts", "broken", "box only" and "leerkarton" are also excluded.
- listings older than 2 hours are skipped, as on OLX.
- usage: 1 request per step (2 for drives), about 2,500 a day when running 24/7. eBay allows 5,000. At `limit_dzienny` (4,500) the bot pauses eBay until midnight. The daily count is stored in `stan_ebay.json`, so it survives restarts.

Used prices come from OLX and Allegro Lokalnie, so eBay listings are compared with what the item would sell for in Poland.

## Rate limiting

- **Few requests:** one category page per site every 30 s, about 2 requests per minute to each site.
- **Random pauses:** 2–5 s between requests to the same site (`przerwa_min_sekund`, `przerwa_max_sekund`).
- **Independent limits:** each site has its own limiter and is queried in parallel.
- **Back-off:** after a 403/429/503 the site is left alone for 5 minutes, then 10, 20… (up to 2 h), respecting `Retry-After`.
- **Night mode:** between 1:00 and 7:00 the next step comes every 2 minutes (`tryb_nocny_od`, `tryb_nocny_do`, `co_ile_sekund_kolejna_kategoria_w_nocy`).

Don't set `co_ile_sekund_kolejna_kategoria` below 15.

## Configuration (`config.ini`)

The full template with comments is [config.example.ini](../config.example.ini). Most useful options:

| Option | Default | Meaning |
|---|---|---|
| `[discord] ostrzezenia_o_awariach` | `tak` | warn when a site has been failing for 15 minutes |
| `[discord] raport_brakujacych_modeli` | `tak` | weekly report of missing models |
| `folder_kategorii` | `categories` | `categories` (prices from listings) or `categories_test` (formula prices) |
| `co_ile_sekund_kolejna_kategoria` | 30 | seconds between steps |
| `czesciej_sprawdzane`, `ile_razy_czesciej`, `max_przerwa_kategorii_minut` | pcs, gpu, cpu, ram; 3; 15 | scheduler priorities |
| `powiadamiaj_o_istniejacych_na_starcie` | `nie` | `nie`: on the first check, alert only about OLX and eBay listings from the last 2 hours and just remember the current Allegro Lokalnie ones. `tak`: also alert about all matching listings on the first Allegro Lokalnie page |
| `olx_max_wiek_oferty_minut` | 120 | skip OLX and eBay listings older than this |
| `[ceny] docelowa_marza_procent` | 30 | how far below the typical used price `cena_max` goes when the new price is unreliable |
| `[ceny] minimalna_cena_procent` | 25 | `cena_min` as a percentage of the typical used price |
| `[ceny] okazja_procent_uzywanej` | 80 | 🔥 threshold as a percentage of the typical used price |
| `[ceny] strony_ogloszen` | 2 | listing pages per site used by `update_prices` |
| `[ebay] vat_importowy_procent`, `oplata_za_odprawe_zl`, `marza_kursowa_procent` | 23, 30, 2 | eBay landed-cost parameters |

## Tests

`run_tests.bat` runs the unit tests (no network needed): keyword and RAM kit matching, OLX attributes, thresholds and learned prices, eBay landed cost, PC valuation (including cases that used to give false alerts), the category scheduler, and OLX and Allegro Lokalnie page parsing. Equivalent command:

```
.venv\Scripts\python.exe -m unittest discover -s tests -t . -v
```

## Running in Docker

```
copy config.example.ini config.ini      # fill in webhook_url
docker compose up -d --build
```

This starts three containers: the bot, Prometheus and Grafana. The bot's state is kept in `./data`.

- Grafana: http://localhost:3000 (login `admin` / `admin`, then change it). It opens on the Bargainnotificator dashboard.
- Prometheus: http://localhost:9090, including the alert rules.
- Raw metrics: http://localhost:9100/metrics. Health check: http://localhost:9100/healthz

All ports are bound to `127.0.0.1` only.

## Monitoring

When `BARGAIN_METRICS_PORT` is set (it is in the container image), the bot serves Prometheus metrics. Running `start.bat` on Windows opens no port.

| Metric | Meaning |
|---|---|
| `bargain_offers_fetched_total{site,category}` | listings downloaded |
| `bargain_offers_fresh_total{site,category}` | new listings (< 2 h old) that were evaluated |
| `bargain_alerts_total{site,category,tier}` | Discord alerts sent, by deal tier (`okazja` = steal, `dobra` = good, `zwykla` = regular) |
| `bargain_alert_failures_total` | alerts that failed to send |
| `bargain_fetch_errors_total{site,kind}` | failed fetches (`blocked` or `error`) |
| `bargain_site_up{site}` | 1 when the last fetch from the site succeeded |
| `bargain_step_duration_seconds{category}` | histogram of the time to check one category |
| `bargain_last_step_timestamp_seconds` | when the last step finished (the liveness probe uses this through `/healthz`) |
| `bargain_ebay_requests_today` | eBay API calls today (daily quota 5,000) |
| `bargain_price_history_offers` | offers in the learned price history |
| `bargain_tracked_items{category}` | active product rows |

[Alert rules](../deploy/monitoring/prometheus/alerts.yml) cover these cases: the bot stuck for 15 minutes, a site failing for 30 minutes, the eBay quota running out, Discord alerts failing, and no listings downloaded for 2 hours. The same file is used by Docker Compose and, wrapped in a `PrometheusRule`, in Kubernetes.

The [Grafana dashboard](../deploy/monitoring/grafana/bargainnotificator.json) has headline numbers (alerts and offers in 24 h, eBay quota, time since the last step), alerts by deal tier, fresh offers by category, site status, fetch errors, step duration and tracked items.

![Grafana dashboard (sample data)](grafana-dashboard.png)

## Kubernetes (local)

The [deploy/](../deploy/) folder contains a [Kustomize](../deploy/kustomization.yaml) setup:

- **Deployment** with one replica and the `Recreate` strategy. Two instances would send every alert twice.
  - The container runs as a non-root user with a read-only root filesystem and no Linux capabilities.
  - Liveness and readiness probes check `/healthz`.
  - CPU and memory requests and limits are set.
- **PersistentVolumeClaim** for the bot's state.
- **Secret** with `config.ini`, which holds the webhook URL and eBay keys. The bot re-reads it every step, so changes need no restart.
- **Service** and **ServiceMonitor** (Prometheus Operator) for the metrics.
- **ConfigMap** with the Grafana dashboard, which the Grafana sidecar picks up automatically.

Monitoring in the cluster comes from the [kube-prometheus-stack](https://github.com/prometheus-community/helm-charts/tree/main/charts/kube-prometheus-stack) Helm chart, with [values sized for a small cluster](../deploy/monitoring/kube-prometheus-stack-values.yaml).

### Running it on your computer (kind)

The cluster runs in Docker with [kind](https://kind.sigs.k8s.io/), so it costs nothing. You need Docker Desktop (running, with about 3 GB of memory for Docker), and kind, kubectl and helm:

```
winget install Kubernetes.kind Kubernetes.kubectl Helm.Helm
```

Then, with `config.ini` in the repository root:

```
powershell -ExecutionPolicy Bypass -File deploy\local\up.ps1      # Windows
./deploy/local/up.sh                                             # Linux, macOS, Git Bash
```

[up.ps1](../deploy/local/up.ps1) and [up.sh](../deploy/local/up.sh) do the same steps:

1. create the kind cluster (only the first time)
2. build the image and load it into the cluster
3. install Prometheus and Grafana (kube-prometheus-stack)
4. create the secret from your `config.ini`
5. apply the manifests and the alert rules, then wait until the bot is running

Run the script again after changing the code or `config.ini`. Open Grafana and Prometheus with port forwarding (only this computer can reach them):

```
kubectl -n monitoring port-forward svc/monitoring-grafana 3000:80                        # http://localhost:3000, admin / admin
kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-prometheus 9090       # http://localhost:9090
kubectl -n bargainnotificator logs deploy/bargainnotificator -f                          # the bot's console output
```

The bot in the cluster keeps its own state (seen offers, learned prices) in the volume. Don't run it alongside `start.bat` with the same webhook, or every alert arrives twice. `deploy\local\down.ps1` (or `down.sh`) deletes the cluster.

## Azure (optional)

To keep the bot running while your computer is off, [deploy/azure/main.bicep](../deploy/azure/main.bicep) runs the same image in Azure without a Kubernetes cluster, which would cost about 50–60 USD a month for a single small bot. Each service has one job:

| Service | Why it's there | Approx. cost / month |
|---|---|---|
| **Container Apps** (Consumption plan) | runs the container (0.25 vCPU, 0.5 GiB, exactly one replica), restarts it when `/healthz` fails | 3–15 USD, depending on how much of the time Azure bills as idle |
| **Container Registry** (Basic) | private image, built in Azure with `az acr build`, so no local Docker is needed | about 5 USD |
| **Key Vault** | `config.ini` with the webhook URL and eBay keys, mounted into the container as a file | a few cents |
| **Storage account** (Azure Files) | `/data`: seen offers and the learned price history survive restarts and new versions | a few cents |
| **Log Analytics** | the bot's console output, 30 days, capped at 0.1 GB a day | free tier (5 GB/month) |
| **Monitor alert + budget** | an e-mail when the bot keeps restarting, and when the month's cost passes 80% of the budget (default 10) | about 0.10 USD |

The app reaches the registry and Key Vault with a managed identity, so no password is stored anywhere. Prometheus and Grafana stay in the local cluster: a managed version of them would cost more than the bot itself. In Azure, the health check, the restart alert and the logs cover the same failures.

```
az login
NAME_PREFIX=mybargainbot ALERT_EMAIL=you@example.com ./deploy/azure/deploy.sh
```

Requirements: Azure CLI and Python 3. [Azure Cloud Shell](https://shell.azure.com) has both, so nothing has to be installed. [deploy.sh](../deploy/azure/deploy.sh) creates the infrastructure, builds the image in the registry and starts the app; run it again to deploy a new version or a changed `config.ini`. It prints the commands for logs, for pausing the app (no compute cost) and for deleting everything (`az group delete`). Some subscriptions, Azure for Students among them, block building in the registry (ACR Tasks). The script then prints how to build the image locally with Docker, push it, and finish with `IMAGE_TAG=v1`.

Students can use [Azure for Students](https://azure.microsoft.com/free/students/) (credit without a credit card). Note that marketplaces block datacenter IP addresses more readily than home connections; blocks show up in the logs as `blocked` fetch errors.

### CI/CD (GitHub Actions)

- [ci.yml](../.github/workflows/ci.yml) runs on every push:
  - lint and unit tests
  - Docker image build with a smoke test of `/metrics` and `/healthz`
  - schema validation of the Kubernetes manifests (kubeconform)
  - a `promtool` check of the alert rules
  - a Bicep build
- [deploy-azure.yml](../.github/workflows/deploy-azure.yml) is started by hand. It builds the image on the GitHub runner, pushes it to Azure Container Registry and rolls it out to Container Apps. It logs in to Azure with OIDC through a managed identity with a federated credential, so no Azure password is stored in GitHub. The required secrets and variables are listed at the top of the file.

## Runtime files

Created by the bot next to the code (in a container: in the `/data` volume), local to each user and git-ignored:

| File | Contents |
|---|---|
| `widziane.json` | IDs of listings already seen. Delete it to start over. Writes are atomic; if the file is somehow corrupted, it is moved to `widziane.json.zepsuty` and the bot carries on |
| `historia_cen.csv` | prices of fresh listings the bot learns from (entries older than 90 days are removed). Delete it to restart learning from the CSV prices |
| `ceny_z_ofert.csv` | what the bot has learned (written hourly) |
| `brakujace.json`, `raport_brakujacych.txt` | data for the missing-models report |
| `stan_ebay.json` | today's eBay request count |
| `bot.log` | the console output (up to 4 files of 5 MB, oldest deleted) |

## Legal notice

This is an educational project for personal use. eBay is accessed through its official API. OLX, Allegro Lokalnie, morele.net and skapiec.pl offer no public API for this purpose, and their terms of service may restrict automated access. Check them yourself before running the bot; you are responsible for how you use it. The bot deliberately keeps its footprint small (about 2 requests per minute per site, randomised pauses, exponential back-off when a site signals overload) and does not publish or redistribute any data it collects. Running it from a cloud provider does not change any of this: it is still one instance making the same small number of requests.
