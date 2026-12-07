# More Shopify review widgets — short design

Asked by Jimmy on 2026-12-07 ("arranca con el 1"): read the other review services small
Shopify stores use, besides Judge.me, to get as many reviews as possible. Paid sources
(paywalled review sites) stay out; the widgets below are free to read: their data is what the
store's own page shows to any visitor.

## Recon (2026-12-07, real Canadian stores)

| Widget | Store checked | Public endpoint (plain HTTP, honest User-Agent) | Key on the page |
|---|---|---|---|
| Okendo | tentree.ca, fitnessavenue.ca | `GET https://api.okendo.io/v1/stores/<subscriberId>/products/shopify-<id>/reviews?limit=25&orderBy=date desc`, then `nextUrl` | `"subscriberId":"<uuid>"`, `data-oke-reviews-product-id="shopify-<id>"` |
| Yotpo | frankandoak.com | `GET https://api-cdn.yotpo.com/v1/widget/<appKey>/products/<shopify id>/reviews.json?per_page=&page=` | `cdn-widgetsrepository.yotpo.com/v1/loader/<appKey>` (or `staticw2.yotpo.com/<appKey>`) |
| Stamped | provinceofcanada.com | `GET https://stamped.io/api/widget/reviews?productId=&apiKey=&storeUrl=&page=&take=` | `data-api-key="pubkey-..."`, `#stamped-main-widget[data-product-id]` |

Not found on the stores checked (left for when a real store turns up): Loox, Junip,
Reviews.io, Fera.

Findings that shape the design:

- All three **group reviews across products** when the store asks (Okendo collections,
  Yotpo groups, Stamped product groups): Province of Canada's "Clark" shirt returned 171
  reviews, none of them about the Clark shirt. Only reviews of the product itself are kept.
- Origin data: Okendo `isIncentivized`, `syndicatedFromSubscriberId` (copied from another
  store of the brand), `externalProvider` (imported); Yotpo `is_incentivized`,
  `source_review_id` (imported). They map to `Review.origin`.
- Country: only Stamped gives it (`location`). Language: Okendo `languageCode`, Yotpo
  `language`; otherwise the French heuristic.

## Decisions (mine)

- **Detection once, at identification.** The product page is already read to identify the
  product; `ProductIdentifier` records which widgets it carries and their public keys in
  `Product.widgets` (`{"okendo": {"subscriber": ..., "product": ...}, ...}`). Each source
  supports a product only when its widget is there: no request is wasted on stores that do not
  use it. Judge.me keeps its current behavior.
- **Circles:** same rule as Judge.me: a Canadian store (`.ca` host or `-ca` locale) feeds
  Quebec and Canada; Quebec keeps French reviews or a Quebec location. Amended 2026-12-07: a
  store whose page says `Shopify.country = "CA"` counts too (Canadian brands on `.com`, such
  as frankandoak.com and provinceofcanada.com). That value is the market the page is served
  for, so a foreign store selling in Canada may also say "CA".
- **Limits:** at most 500 reviews per widget and product, pages fetched one after another.
- **Origins:** new labels "incentivada (recibió algo a cambio)" and "copiada de otra tienda de
  la marca"; imported ones reuse "importada de otra plataforma".
- **Tests:** fixtures are real responses trimmed to a few reviews, reviewer names replaced.

## Approaches considered

- Detect at identification and record it on `Product` (chosen): the page is read once.
- Each source re-reads the store page for its key: one more store request per source and
  circle, against stores that already rate-limit (Eonfit 429).
- Try every widget API blindly: requests to services the store does not use.
