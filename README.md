# Bargain Notificator

[![last commit](https://img.shields.io/github/last-commit/s22919/bargainnotificator)](https://github.com/s22919/bargainnotificator/commits/main)
[![top language](https://img.shields.io/github/languages/top/s22919/bargainnotificator)](https://github.com/s22919/bargainnotificator)
[![code size](https://img.shields.io/github/languages/code-size/s22919/bargainnotificator)](https://github.com/s22919/bargainnotificator)
[![CI](https://github.com/s22919/bargainnotificator/actions/workflows/ci.yml/badge.svg)](https://github.com/s22919/bargainnotificator/actions/workflows/ci.yml)
![tests](https://img.shields.io/badge/tests-42%20passing-brightgreen)
![License: MIT](https://img.shields.io/badge/license-MIT-blue)

![Python 3.10+](https://img.shields.io/badge/Python_3.10%2B-3776AB?logo=python&logoColor=white)
![eBay Browse API](https://img.shields.io/badge/eBay_Browse_API-E53238?logo=ebay&logoColor=white)
![Discord webhooks](https://img.shields.io/badge/Discord_webhooks-5865F2?logo=discord&logoColor=white)
![BeautifulSoup](https://img.shields.io/badge/BeautifulSoup-4B8BBE?logo=python&logoColor=white)
![curl_cffi](https://img.shields.io/badge/curl_cffi-073551?logo=curl&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)
![Kubernetes](https://img.shields.io/badge/Kubernetes-326CE5?logo=kubernetes&logoColor=white)
![Prometheus](https://img.shields.io/badge/Prometheus-E6522C?logo=prometheus&logoColor=white)
![Grafana](https://img.shields.io/badge/Grafana-F46800?logo=grafana&logoColor=white)
![Azure](https://img.shields.io/badge/Azure_Container_Apps-0078D4?logo=microsoftazure&logoColor=white)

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
- **Runs anywhere and is observable:** a hardened Docker image, Kubernetes manifests with
  self-healing health checks, Prometheus metrics and alert rules, a Grafana dashboard, and an
  optional low-cost Azure deployment defined as code.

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
| Containers | Docker (non-root, read-only filesystem), Docker Compose |
| Orchestration | Kubernetes (kind locally), Kustomize, Helm |
| Observability | Prometheus (metrics, alert rules, Operator), Grafana |
| Cloud | Azure Container Apps, Container Registry, Key Vault, Azure Files, Log Analytics, managed identity; Bicep |
| CI/CD | GitHub Actions (tests, image smoke test, manifest and rule validation, OIDC deploy to Azure) |

## Project structure

| File | Responsibility |
|---|---|
| `main.py` | Main loop, category scheduler, deduplication |
| `scrapers.py`, `http_client.py` | Fetching and parsing OLX, Allegro Lokalnie and shop prices |
| `ebay.py` | eBay Browse API client, landed-cost calculation |
| `items.py` | Product catalogue and keyword matching |
| `bundles.py` | Bundles and complete PCs |
| `prices.py` | Learned prices and price thresholds |
| `discord_webhook.py` | Alert formatting and sending |
| `report.py` | Weekly report of missing models |
| `categories.py` | Category IDs, Polish display names and accepted old names |
| `metrics.py` | Prometheus metrics and the `/healthz` endpoint |
| `storage.py` | File locations (local or container volume) and atomic writes |
| `update_prices.py` | CLI that recalculates baseline prices from current listings |
| `categories/` | Product catalogue, one CSV per category |
| `tests/` | Automated tests |
| `Dockerfile`, `compose.yaml` | Container image; local stack with Prometheus and Grafana |
| `deploy/` | Kubernetes manifests, local cluster scripts, monitoring config and dashboard, Azure template |
| `.github/workflows/` | CI and deployment to Azure |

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
category scheduler, HTML parsing and old category names from before the English rename.

```bash
python -m unittest discover -s tests -t . -v
```

## Deployment and monitoring

The same container image runs in three ways:

| Where | Command | What you get |
|---|---|---|
| Docker Compose | `docker compose up -d --build` | the bot, Prometheus and Grafana on `localhost` |
| Kubernetes, locally ([kind](https://kind.sigs.k8s.io/)) | `deploy\local\up.ps1` (Windows) or `deploy/local/up.sh` | the bot plus kube-prometheus-stack: self-healing via a `/healthz` liveness probe, config in a Secret, state on a persistent volume, metrics discovered through a ServiceMonitor |
| Azure Container Apps (optional) | `deploy/azure/deploy.sh` | the bot running without your computer, for about 10–20 USD a month: config in Key Vault, state on Azure Files, logs in Log Analytics, an e-mail alert on restarts and a cost budget; no stored passwords thanks to a managed identity |

The bot exposes Prometheus metrics (offers, alerts by deal tier, fetch errors, site status,
step duration, eBay quota). Five alert rules catch a stuck bot, a site that is down, the eBay
quota running out, failing Discord alerts and missing listings.

![Grafana dashboard (sample data)](docs/grafana-dashboard.png)

## Documentation

- [Full reference (English)](docs/REFERENCE.md): catalogue columns, matching rules, price
  learning, every configuration option, metrics, Kubernetes, Azure and CI/CD in detail.
- [User guide (Polish)](docs/USER_GUIDE.pl.md): the same for Polish-speaking users.

Code, files and folders are named in English. CSV columns, `config.ini` keys and Discord
messages are in Polish, because the bot's users are Polish.

Developed with Claude Code as a coding assistant.

## License

[MIT](LICENSE)
