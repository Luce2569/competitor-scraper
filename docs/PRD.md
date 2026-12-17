# Competitive Edge PRD

Dec 17, 2026 · @Luce · Status: Draft v0.1

## Overview

Competitive Edge is a web app for small design companies that automatically tracks competitors' products at Australian online retailers and shows every change in one dashboard.

**Problem.** Small design companies track competitors today by visiting retailer websites and copying product names, prices, materials and photos into Excel. It takes hours each week, the sheet goes stale quickly, and short promotions and new launches are missed.

**Solution.** A design company picks the competitors and retailers to watch. The app finds those products, scrapes them on a schedule, keeps every change, and shows new launches, price moves and stock changes, so the spreadsheet is no longer needed.

**Copy watch (differentiator, Phase 4).** A brand uploads photos of its own designs, and the app scans Australian retailers and marketplaces each week for lookalikes, keeping a dated evidence file it can hand to a lawyer. Existing brand-protection tools such as MarqVision chase counterfeits on marketplaces for larger brands, not retailer lookalikes for small labels (market research).

**Phase 1 aim.** Each customer company can track up to about 500 competitor products across the 3 launch retailers (Kmart, Bonds, Big W), with data no more than 24 hours old, and export it to Excel at any time.

**Release phases.** The product ships in four phases, in this order:

1. **Competitor range tracking.** Self-serve: enter a competitor's website, pick the ranges to watch, and tracking starts.
2. **Own-brand comparison.** How competitors' ranges, prices and activity compare with the customer's own range and performance.
3. **Chat.** Ask questions about competitors and your own performance in plain English.
4. **Copy watch.** Weekly lookalike scan of the brand's own designs, with dated evidence.

## Goals and non-goals

### Goals by phase

1. **Phase 1.** Replace the competitor spreadsheet: a customer sets up tracking of competitor ranges themselves, and every product's price, sale, stock, specs and image refresh daily with full history, change alerts and Excel export. Several customer companies are served, each seeing only its own data.
2. **Phase 2.** Show how the customer's own range, prices and sales compare with each competitor's.
3. **Phase 3.** Let anyone on the team get answers about competitors and their own performance by asking in plain English.
4. **Phase 4.** Find lookalikes of the brand's own designs each week and keep dated evidence of each one.

### Non-goals for version 1

- Automatic repricing, or connecting to the customer's own online store.
- Retailers outside Australia.
- Marketplace sellers and in-store-only prices.
- Sites that require a login to see prices.
- Self-serve card billing at first; early customers are invoiced by hand.
- Mobile apps (the dashboard should still work on a phone).

## Users and personas

The customer is a small Australian design company (assumed 2 to 20 people) in fashion or homewares, with no in-house data team.

| Persona | What they need | How often |
|---|---|---|
| Designer or product developer (primary) | See what competitors launch, in which materials, colours and price points, to inform their own range | Weekly |
| Founder or commercial lead | Know where competitors price and how often they discount | Weekly |
| Account admin (often the founder) | Add competitors, products and teammates; fix broken pages | As needed |

## Assumptions and open questions

Luce has confirmed the product is sold to small fashion and homewares design companies, covers Australian retailers, and tracks competitors' whole ranges within chosen sub-categories. Everything else below is a working assumption until confirmed.

| Topic | Working assumption | Open question |
|---|---|---|
| Business model | Monthly subscription per company | What would a small design company pay per month? |
| Design category | Confirmed: fashion and homewares | Which sub-categories first (for example socks, bras, bedding)? |
| Retailers | Confirmed launch set: Kmart, Bonds and Big W (prices in AUD incl. GST) | Which retailers or brands come next, and is 3 enough for pilots? |
| What is tracked | Confirmed: a competitor's whole range within chosen sub-categories, such as socks or bras | How many products does one competitor's range in a sub-category usually hold? |
| Fields | Name, price, sale price, promotion, stock, sizes in stock, fabric or materials, dimensions, colours, main image, URL | Which columns are in their Excel sheets today? |
| Own products | Optional link from a competitor product to one of the customer's own | Do customers compare against their own range, or just watch the market? |
| Freshness | Once a day, overnight Australian time | Is daily enough? |
| Scale at launch | Up to 10 customers, about 500 products each | Do you have pilot customers lined up, and how many? |

## Scope and user stories by phase

Phase 1 ships the smallest loop that replaces the spreadsheet: company sign-up, add a competitor website, pick ranges, daily scrape, product table, alerts, Excel export. Each later phase builds on the data Phase 1 collects.

### Phase 1: Competitor range tracking (self-serve)

| ID | User story | Priority |
|---|---|---|
| US1 | As an account admin, I set up my company and invite teammates. | Must |
| US2 | As a designer, I enter a competitor's website, and the app shows its categories so I can pick the ranges to watch, such as socks or bras. | Must |
| US3 | As a designer, I paste product URLs or upload a CSV from my existing Excel sheet to start tracking quickly. | Must |
| US4 | As a designer, I see a table of tracked products with image, price, sale, stock, materials and colours, filtered by competitor and category. | Must |
| US5 | As a designer, I see which products a competitor launched or dropped since my last visit. | Must |
| US6 | As a founder, I open a product and see its price and stock history. | Must |
| US7 | As a designer, I get a daily or weekly email of new launches, price drops, promotions and stock-outs. | Must |
| US8 | As a designer, I export any view to Excel or CSV. | Must |
| US9 | As an admin, I see which products failed to update. | Should |
| US10 | As a founder, I pay for a monthly plan by card. | Could |

### Phase 2: Own-brand comparison

| ID | User story | Priority |
|---|---|---|
| OB1 | As a founder, I add my own website so my range is tracked the same way as competitors'. | Must |
| OB2 | As a founder, I connect my store (Shopify first) or upload a sales CSV so my sales sit beside competitor activity. | Must |
| OB3 | As a designer, I compare my range with a competitor's in a sub-category: number of styles, price ladder, colours and materials. | Must |
| OB4 | As a founder, I compare my discount frequency and depth with each competitor's. | Must |
| OB5 | As a founder, I see my sales by sub-category over time, with competitor launches and promotions marked on the same chart. | Should |
| OB6 | As a designer, I link a competitor product to one of mine to see the price gap. | Should |

### Phase 3: Chat

| ID | User story | Priority |
|---|---|---|
| CH1 | As a designer, I ask in plain English, "Which competitors discounted bras this month?", and get an answer from my tracked data. | Must |
| CH2 | As a founder, I ask how my sock prices compare with a competitor's and get a table or chart I can export. | Must |
| CH3 | As a user, I see which products and dates each answer is based on, so I can check it. | Must |
| CH4 | As a user, I get a clear "I don't have that data" instead of a guess. | Must |
| CH5 | As a founder, I ask for a weekly summary in chat and pin it to the overview. | Could |

### Phase 4: Copy watch

| ID | User story | Priority |
|---|---|---|
| CW1 | As a designer, I upload photos of my designs with their name, sub-category and release date. | Must |
| CW2 | As a designer, I get a weekly list of possible lookalikes, each shown side by side with my design and a similarity score. | Must |
| CW3 | As a designer, I mark each one as a lookalike, not similar, or ignore, so the list gets cleaner over time. | Must |
| CW4 | As a founder, I download a dated evidence file for a confirmed lookalike to send to my lawyer. | Must |
| CW5 | As a founder, I see whether a confirmed lookalike is still on sale, and at what price. | Should |
| CW6 | As a designer, I attach proof of creation (sketches, sample or order dates) to a design. | Should |

## Phase 1: Data collection requirements

The scraper revisits every confirmed listing on a schedule and stores one observation per listing per run, even when nothing changed.

**Launch retailers.** Kmart, Bonds and Big W. Kmart and Big W are mass retailers selling many brands and private labels; Bonds is a single brand's own store. Each needs its own legal check, robots.txt review and parser before it is switched on, in discovery week.

**Sources, in order of preference**

1. Official retailer APIs or product feeds, where offered.
2. Structured data already in the page (schema.org Product markup, JSON embedded in the page).
3. HTML parsing with a per-retailer selector set, kept in configuration rather than code.
4. A headless browser only for retailers that render prices with JavaScript, since it is slower and costs more.

**Fields captured per observation:** timestamp, listing URL, regular price, sale price, promotion text, stock status, currency, sizes in stock, materials, dimensions, colours, main image, scrape status and error reason.

**Product discovery.** The main unit of tracking is a competitor's range in a sub-category, such as socks or bras. The customer adds that category page, and the app tracks every product on it and flags new and removed products on each run. Single product URLs can be added too. Linking a competitor product to the customer's own product is optional and manual in version 1.

**Scheduling and politeness**

- Default one full run a day, overnight Australian Eastern time, configurable per retailer.
- Respect robots.txt, rate-limit to roughly one request every few seconds per site, and identify the crawler honestly.
- Retry failed pages with back-off; after 3 failed runs, flag the listing for review.
- When a retailer's success rate drops below 90%, which usually means the site layout changed, the AI scrape monitor (below) diagnoses and repairs it.

**Data quality checks:** reject prices of zero, flag changes larger than 50% for review before alerting, and store the raw page snippet for 30 days to debug bad parses.

## Phase 1: AI scrape monitor requirements

An AI agent reviews every scrape run, catches broken or suspicious data, and repairs the extraction rules, so a retailer redesign is fixed within hours instead of waiting for a developer. Risky fixes wait for a person to approve.

**Detection.** Cheap rule-based checks run on every run first; the agent only looks at what they flag, plus a daily sample.

- Run health: success rate per retailer, error pages, runs that take too long.
- Missing data: a field (price, image, sizes) suddenly empty across many products.
- Suspicious values: zero prices, changes over 50%, a whole range vanishing overnight, duplicates.
- Layout change: the page structure differs from the last good run.
- Daily spot check: the agent reads a sample of live product pages per retailer (assumed 20) and compares what it sees with what was extracted.

**Repair**

1. The agent diagnoses the cause by comparing the failing page with the last good one: layout change, blocked request, product removed, or one-off error.
2. For a layout change, it writes new extraction rules and tests them on the last good run and on today's pages.
3. Low-risk fixes apply automatically: tests pass on every sample page and values match the previous run within tolerance.
4. Riskier fixes wait for approval: anything that changes which products are in a range, how prices are read, or more than 10% of values.
5. Flagged data is quarantined, held back from the dashboard and alerts until it is fixed or confirmed, so customers never get a false "price drop" email.
6. Every action is logged with what the agent saw, what it changed, test results and who approved; any fix rolls back in one click.

**Limits**

- Never works around a block: no CAPTCHA solving, no disguising the crawler, no ignoring robots.txt or rate limits. A blocked retailer goes to a person.
- Changes only the extraction rules, never application code, data already stored, or the database structure.
- Escalates to a person when a retailer still fails after 2 repair attempts or 24 hours.

**Who sees it.** An internal operations view for the Competitive Edge team shows the repair queue, approvals and log. Customers see only a "last updated" time per retailer and a notice when one is delayed.

**Targets:** a broken retailer is back within 24 hours; 99% of alerts customers receive are based on correct data.

**Risks**

- A wrong automatic fix quietly corrupts data. Mitigated by tolerance checks, quarantine, rollback and an approve-every-fix mode for the first weeks.
- Model costs grow with failures. Mitigated by running the agent only on flagged items and daily samples, with a monthly cap.

| Topic | Working assumption | Open question |
|---|---|---|
| Model | A Claude model with page reading and tool use | None yet |
| Automatic fixes | Every fix needs approval for the first 4 weeks, then low-risk fixes apply automatically | Are you comfortable with automatic fixes after that? |
| Who approves | Confirmed: Luce, to start with; not customers | Deferred: check frequency and cover arrangements, to settle after launch |
| Running cost | Under about A$100 a month at launch scale, to measure in the pilot | Is there a budget ceiling? |

## Phase 1: Dashboard and alerts requirements

The home screen answers one question in under 10 seconds: what did my competitors launch, change or discount this week?

**Screens**

1. **Overview.** New launches, biggest price moves and promotions in the last 7 days, and data health.
2. **Product table.** One row per tracked product: image, name, competitor, retailer, price, sale price, stock, sizes in stock, materials, colours. Sort, filter, save views and export to Excel. Promotions and stock-outs shown as badges; an optional column shows the price gap to a linked own product.
3. **Product detail.** Price and stock history over 30, 90 or 365 days, promotion periods shaded, and a link to the live listing.
4. **Competitor view.** One competitor's range: product count, price range by category, launches over time, and how often they discount.
5. **Admin.** Teammates, competitors and pages watched, CSV import, failed updates.

**Alerts**

- Daily email digest after the overnight run, grouped by change type.
- Rules the user sets: price drop above X%, a new product launch, a new promotion, out of stock or back in stock.
- Every alert links to the product detail screen.
- Immediate alerts (Slack or email) are a later option if refresh moves beyond daily.

## Phase 2: Own-brand comparison requirements

Phase 2 answers "how do we compare?" by putting the customer's own range, prices and sales beside each competitor's, using the same data model as Phase 1.

**Where own-brand data comes from**

1. **Own website.** Scraped exactly like a competitor, so ranges, prices and promotions compare like for like.
2. **Sales and stock.** A read-only store connection (Shopify first) or a monthly CSV upload: units, revenue and stock by product and week.
3. Own product details not on the website (cost price, launch date) can be added by CSV; optional.

| Comparison | What the customer sees |
|---|---|
| Range size | Number of styles per sub-category, mine against each competitor, over time |
| Price ladder | Spread of prices per sub-category: entry, core and premium price points, mine against theirs |
| Colour and material mix | Share of styles by colour and fabric, mine against theirs |
| Launch cadence | New styles per month, mine against theirs |
| Discounting | How often and how deeply each brand marks down, and for how long |
| Stock signals | Share of a competitor's sizes out of stock, as a rough sign of what sells; competitor sales are never visible |
| Own performance in context | My sales by sub-category over time, with competitor launches and promotions marked on the same chart |

**Rules**

- Store connections are read-only and can be disconnected at any time; sales data is never shown outside the customer's account.
- Every competitor figure is labelled as observed from public websites, so it is not mistaken for competitor sales.
- Comparisons work without a store connection; sales-based views appear once sales data is added.

| Topic | Working assumption | Open question |
|---|---|---|
| Store platform | Most customers sell on Shopify, so it is built first | Which platforms do your customers use (Shopify, WooCommerce, BigCommerce)? |
| Performance measures | Units, revenue and sell-through by sub-category | Which numbers do customers judge their own performance by? |
| Wholesale | Out of scope; only direct online sales | Do customers also sell through retailers whose data matters? |

## Phase 3: Chat requirements

Phase 3 adds a chat panel where anyone on the team asks questions in plain English and gets answers drawn only from their own account's data.

**What it does**

- Answers questions across competitor tracking (Phase 1) and own-brand data (Phase 2), for example "Which competitors discounted bras this month?" or "How does our sock price ladder compare with Brand X?".
- Replies with a short answer plus a table or chart when that helps, which can be exported to Excel.
- Shows the products, dates and filters behind every answer, with links into the dashboard.
- Says plainly when the data does not cover the question, rather than guessing.
- Is read-only: it cannot change tracking settings, send messages or contact retailers.

**How it works:** a large language model (for example Claude) turns the question into queries against the account's database through a fixed set of read-only tools, then writes the answer from the results. It never sees another account's data.

**Rules**

- Each account's chat history is private to that account and can be deleted by the account admin.
- Monthly question limits per plan keep model costs predictable.
- Answers carry the as-of time of the data used.

| Topic | Working assumption | Open question |
|---|---|---|
| Where chat lives | In the web app only | Would customers rather ask in Slack or email? |
| Usage | About 100 questions per account per month | How often would your customers use it? |
| Packaging | Included in higher plans | Should chat be a paid add-on? |

## Phase 4: Copy watch requirements

Copy watch gives a brand a weekly list of possible lookalikes of its own designs at Australian retailers and marketplaces, each with dated evidence. It flags visual similarity; it never decides whether something is a legal copy.

**How it works**

1. The brand uploads each design: one or more photos (front, detail, print), name, sub-category and release date, plus optional proof of creation.
2. Each week the app compares every design against product images collected from the watched retailers in the same sub-category, plus selected marketplaces.
3. An image-similarity model scores each candidate, helped by category, colour and print cues. Candidates above a threshold go to a review queue.
4. The brand marks each candidate as lookalike, not similar, or ignore. Decisions tune the threshold and are never shown again as new.
5. Confirmed lookalikes stay monitored: still on sale, current price, and new listings of the same product.

**Evidence file**

- Captured at first detection, then again each week while the listing is live.
- Holds a full-page screenshot, page URL, retailer, product name, price, capture time (AEST and UTC) and a file hash so later changes can be detected.
- Places the brand's own design, its release date and any proof of creation beside the lookalike.
- Downloads as a PDF summary plus a zip of the original captures. Captures are never edited after they are taken.

**Legal limits**

- Whether a lookalike is unlawful depends on things like registered designs, copyright in prints and artwork, and trade marks. That is for the brand's lawyer, not the app.
- The app says "possible lookalike", never "copy", "infringement" or "counterfeit".
- No automated takedown notices or messages to retailers in version 1; the brand decides what to do.
- Evidence is private to the brand and used only for its own legal advice.
- Get legal advice on the evidence format before launch, so the files are useful in a real dispute.

| Topic | Working assumption | Open question |
|---|---|---|
| Scan frequency | Weekly | Is weekly fast enough to act on a copy? |
| Where it looks | The watched retailers plus 2 to 3 large marketplaces | Which marketplaces matter most to your customers? |
| Volume | Up to 200 designs per brand | How many designs does a typical customer release a year? |
| Accuracy | At least half of flagged candidates are real lookalikes | Would brands accept more false alarms to miss fewer copies? |
| Packaging | Included in every plan | Should Copy watch be a paid add-on? |

## Data model

Twelve core tables hold everything across the four phases. Every row belongs to one customer account, and observations are append-only so history is never lost.

| Table | Phase | Key fields | Notes |
|---|---|---|---|
| Account | 1 | id, company name, plan, created | One customer company |
| User | 1 | id, account id, email, role | Teammates in that company |
| Competitor | 1 | id, account id, name, website, ranges watched, scrape method, schedule, is own brand | A brand or retailer being watched; the customer's own site is one too (Phase 2) |
| Tracked product | 1 | id, account id, competitor id, URL, name, category, materials, dimensions, colours, image, first seen, linked own product | Found in a watched range or added by URL |
| Observation | 1 | tracked product id, scraped at, price, sale price, promo text, stock status, sizes in stock, status, error | One row per product per run, never edited |
| Alert | 1 | id, account id, rule, tracked product id, triggered at, sent at | Rules and the alerts they fired |
| Store connection | 2 | id, account id, platform, status, last sync | Read-only link to Shopify or another store |
| Sales record | 2 | account id, own product id, week, units, revenue, stock | From the store connection or a CSV |
| Chat message | 3 | id, account id, user id, question, answer, queries run, created | Private to the account, deletable by its admin |
| Design | 4 | id, account id, name, sub-category, release date, images, proof files | The brand's own designs for Copy watch |
| Lookalike match | 4 | id, design id, listing URL, retailer, similarity score, status, first seen, last seen | One candidate and the brand's decision on it |
| Evidence capture | 4 | match id, captured at, screenshot, page snapshot, price, file hash | Never edited after capture |

At 10 customers with 500 products each and one run a day, that is about 5,000 observations a day, under 2 million rows a year: one small Postgres database is enough. A page watched by several customers can later be scraped once and shared to cut cost.

## Non-functional, legal and compliance

The biggest non-technical risk is each retailer's terms of use, so every retailer is reviewed before it is switched on.

**Legal and ethical scraping**

- Collect only public product data (price, stock, promotion). No personal data and nothing behind a login.
- Check each retailer's terms of use and robots.txt before adding it, and record the outcome on the retailer record.
- Prefer an official API or affiliate feed where one exists.
- Show data only to the customer who tracks it; never republish it publicly. Store product images as small thumbnails linked to the source, since the images belong to the retailer.
- Get Australian legal advice before launch, covering retailer terms of use, copyright in product images and listings, and the Privacy Act 1988.

**Reliability and performance**

- The daily run finishes by 7 AM Australian Eastern time.
- 95% or more of active listings scraped successfully each day.
- Dashboard pages load in under 2 seconds at v1 scale.

**Security**

- Sign-in required for every page; one login per person, and each company sees only its own data.
- Secrets (API keys, proxy credentials) kept in the hosting provider's secret store, never in code.
- Daily database backups kept for 30 days.

**Operations:** hosted on a managed platform with a scheduler; a status log for every run; scraper selectors editable without a redeploy.

## Success metrics

Phase 1 succeeds if pilot customers stop updating their competitor spreadsheet within the first month.

| Phase | Metric | Target 4 weeks after the phase ships |
|---|---|---|
| 1 | Pilot customers who stop updating their own competitor spreadsheet | 3 of 5 or more |
| 1 | Pilot customers still active weekly | 4 of 5 or more |
| 1 | Tracked products updated successfully each day | 95% or more |
| 1 | Product details correct when spot-checked | 98% or more |
| 1 | Time customers spend on competitor tracking | Down 80% from their baseline |
| 2 | Active customers who add their own site or sales data | 60% or more |
| 3 | Chat answers judged correct in spot checks | 95% or more |
| 3 | Active customers who ask at least one question a week | 40% or more |
| 4 | Copy watch candidates the brand confirms as lookalikes | 50% or more |
| 4 | Pilot brands that download at least one evidence file | 2 of 5 or more |

## Milestones and risks

The product ships in four phases, each starting only when the gate before it is met. Phase 1 takes about 8 weeks for one developer; timing for Phases 2 to 4 is set once Phase 1 pilots are running.

### Phase 1 build steps (estimates)

1. **Discovery, week 1.** Confirm first sub-categories; legal and robots.txt check for Kmart, Bonds and Big W.
2. **Scraper pilot, weeks 2 to 3.** 2 of the 3 launch retailers, 50 products. Gate: 95% scrape success for 7 days.
3. **Core app, weeks 4 to 6.** Self-serve setup, product table, history, email alerts, Excel export, and the AI scrape monitor with every fix approved by hand. Gate: pilot customers use it weekly.
4. **Scale up, weeks 7 to 8.** All 3 launch retailers and about 500 products per customer, then more retailers as customers ask.

### Risks

| Risk | Phase | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| A retailer blocks the scraper or forbids it in its terms | 1 | Medium | High | Legal check per retailer, polite rate limits, official feeds where available, accept dropping that retailer |
| Retailer redesigns break the parser | 1 | High | Medium | Prefer structured data, selectors in config, success-rate alerts |
| Prices shown only after JavaScript runs | 1 | Medium | Medium | Headless browser for those retailers only |
| Customers won't connect their store or share sales data | 2 | Medium | Medium | Comparisons work from website data alone; CSV upload as a fallback |
| Customers read stock-outs as competitor sales | 2 | Medium | Medium | Label every competitor figure as observed from public websites |
| Chat gives a confident wrong answer | 3 | Medium | High | Read-only tools, answers show their sources, "no data" over guessing, spot checks before launch |
| Chat model costs grow with use | 3 | Medium | Medium | Monthly question limits per plan |
| Copy watch flags too many false lookalikes, and brands stop reviewing | 4 | Medium | High | Same sub-category only, threshold tuned by brand decisions, test on pilot designs before launch |
| A brand treats a flag as proof of copying and acts on it | 4 | Medium | High | Neutral wording, clear notice that the app does not judge legality, recommend legal advice |
| Evidence files are not accepted by a lawyer or court | 4 | Low | High | Legal advice on capture format, hashes and timestamps, originals never edited |
| Running costs grow with scale, images or proxies | All | Low | Medium | Daily range runs and weekly Copy watch scans by default, cost reviewed at each gate |
