# Bargain Notificator

[![last commit](https://img.shields.io/github/last-commit/s22919/bargainnotificator)](https://github.com/s22919/bargainnotificator/commits/main)
[![top language](https://img.shields.io/github/languages/top/s22919/bargainnotificator)](https://github.com/s22919/bargainnotificator)
[![code size](https://img.shields.io/github/languages/code-size/s22919/bargainnotificator)](https://github.com/s22919/bargainnotificator)
![tests](https://img.shields.io/badge/tests-40%20passing-brightgreen)
![License: MIT](https://img.shields.io/badge/license-MIT-blue)

![Python 3.10+](https://img.shields.io/badge/Python_3.10%2B-3776AB?logo=python&logoColor=white)
![eBay Browse API](https://img.shields.io/badge/eBay_Browse_API-E53238?logo=ebay&logoColor=white)
![Discord webhooks](https://img.shields.io/badge/Discord_webhooks-5865F2?logo=discord&logoColor=white)
![BeautifulSoup](https://img.shields.io/badge/BeautifulSoup-4B8BBE?logo=python&logoColor=white)
![curl_cffi](https://img.shields.io/badge/curl_cffi-073551?logo=curl&logoColor=white)

A bot that finds underpriced PC hardware on second-hand marketplaces (OLX, Allegro Lokalnie,
eBay) and sends an alert within minutes of a listing going live. For every offer it works out
what is actually being sold, what it is worth used and new, and what it would really cost to
buy, then rates the deal and warns about likely scams. It learns prices from the market as it
runs, so its thresholds stay current without manual updates.

I use it to buy and resell used PC parts; it runs around the clock.

## What it does

- **Monitors ~900 products** across 8 categories (CPUs, GPUs, RAM, motherboards, SSD/HDD,
  PSUs, cases, cooling) plus complete desktop PCs.
- **Matches messy listing titles** to products with a custom matching engine that handles
  different spellings (`RTX3060`, `rtx 3060 12gb`, `NH-D15` / `NHD15`), RAM kit sizes,
  memory variants and false positives such as "cooler *for* Ryzen 5 3600".
- **Values bundles and complete PCs** by recognising their parts and summing the part prices.
- **Learns market prices** from the offers it sees: a time-weighted median with outlier
  filtering, blended with a baseline estimate when there is little data.
- **Calculates the real cost of eBay offers:** item + shipping to Poland, NBP exchange rate,
  import VAT and customs fee for non-EU sellers.
- **Rates every deal** (🔥 great / 🟢 good / ⚪ ordinary) and pings `@everyone` only for the
  good ones. It also flags likely scams (requests to move to WhatsApp, prepayment, very new
  accounts with suspiciously low prices).
- **Reports on itself:** alerts when a marketplace stops responding and when it recovers,
  plus a weekly report of popular models missing from the catalogue.

## How it works

```mermaid
flowchart LR
  Scheduler["Scheduler<br/>one category per step,<br/>busy categories more often"] --> Fetch

  subgraph Fetch["Fetchers"]
    OLX["OLX<br/>(HTML)"]
    AL["Allegro Lokalnie<br/>(HTML)"]
    EB["eBay Browse API<br/>(OAuth 2.0)"]
  end

  Fetch --> Match["Matching engine<br/>products · bundles · PCs"]
  Catalogue[("Product catalogue<br/>CSV")] --> Match
  Match --> Price["Pricing<br/>learned used price,<br/>new-unit price, landed cost"]
  History[("Price history")] <--> Price
  Price --> Discord["Discord webhook<br/>rated alert"]
```

Each step fetches **one page of the newest listings for a whole category** and matches
every listing against all products locally. This keeps the load on each marketplace at about
2 requests per minute, however many products are tracked.

### Responsible scraping

- Random 2–5 s pauses between requests and a separate rate limit for each marketplace
- Exponential backoff after HTTP 429/403 (5 min, 10 min, 20 min … up to 2 h)
- Slower night mode between 1:00 and 7:00
- eBay through its official API, with a daily request budget kept below the API limit

## Tech stack

| Area | Technologies |
|---|---|
| Language | Python 3.10+ |
| Scraping | curl_cffi, BeautifulSoup, lxml |
| APIs | eBay Browse API (OAuth 2.0 client credentials), NBP exchange rates |
| Notifications | Discord webhooks (rich embeds) |
| Data | CSV (product catalogue, price history), JSON (state), INI (configuration) |
| Tests | unittest |

## Project structure

| File | Responsibility |
|---|---|
| `main.py` | Main loop, category scheduler, deduplication |
| `scrapers.py`, `http_client.py` | Fetching and parsing OLX, Allegro Lokalnie and shop prices |
| `ebay.py` | eBay Browse API client, landed-cost calculation |
| `items.py` | Product catalogue and keyword matching |
| `bundles.py` | Bundles and complete PCs |
| `ceny.py` | Learned prices and price thresholds |
| `discord_webhook.py` | Alert formatting and sending |
| `raport.py` | Weekly report of missing models |
| `aktualizuj_ceny.py` | CLI that recalculates baseline prices from current listings |
| `kategorie/` | Product catalogue, one CSV per category |
| `testy/` | Automated tests |

## Getting started

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp config.example.ini config.ini # then paste your Discord webhook URL
python main.py
```

eBay is optional: add free API keys from [developer.ebay.com](https://developer.ebay.com)
to the `[ebay]` section of `config.ini`. Secrets stay in `config.ini`, which is not committed.

On Windows you can also use `start.bat`, which sets everything up on the first run.

### Tests

The tests run offline. They cover keyword matching, RAM kits, OLX parameters, price thresholds
and learned prices, eBay landed cost, PC valuation (including past false alarms), the
category scheduler and HTML parsing.

```bash
python -m unittest discover -s testy -t . -v
```

## Documentation

The full user guide (in Polish) covers catalogue columns, matching rules, price learning and
every configuration option: [`docs/USER_GUIDE.pl.md`](docs/USER_GUIDE.pl.md).

Developed with Claude Code as a coding assistant.

## License

[MIT](LICENSE)
