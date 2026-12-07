# Product details and photos on the HTML page — short design

Approved in conversation on 2026-12-07.

## Why

The page should show what was analyzed before what reviewers said: the exact link that was
given, the product's photos and what the store says about it. Review photos should be easy to
browse at a glance, and each one should open the real photo.

## What changes

1. **Top of the page:** the input URL, exactly as given (not cleaned), then product photo
   thumbnails: the first 8, with a "ver las N" button for the rest. Each thumbnail opens the
   full image in a new tab.
2. **"Características" card,** under the header: brand, options (e.g. Color: Black, Red),
   a variant table (name, price, SKU) and the store's description as plain-text paragraphs.
   No currency is shown: the Shopify .json has none, and the JSON-LD's can disagree with the
   store's country (Eonfit .ca says USD).
3. **"Fotos de las reseñas" card,** at the end: every review photo as a thumbnail labelled
   with its review number; the thumbnail opens the real photo. Inside each review the
   "Foto 1" links become small thumbnails too.

## Decisions (mine)

- Photos load from the internet. Text works offline; inlining images would weigh tens of MB.
- Thumbnail URLs: Shopify (`cdn.shopify.com`, `/cdn/shop/`) and Judge.me
  (`review-images.judgeme.com`) get `width=240`. Amazon: the size suffix (`._SY88_.`) is removed
  for the full photo; the original small one is the thumbnail. Other hosts: same URL for both.
- Sources this round: Shopify's `<url>.json` (images, options, variants, `body_html`) and
  JSON-LD (`image`, `description`). On a Shopify page the .json is now always read, even when
  JSON-LD identified the product; if it fails, the JSON-LD product is kept. Amazon product
  characteristics come in a later iteration.
- Shopify's placeholder option `Title: Default Title` is dropped; a single "Default Title"
  variant is shown as "Única".
- Product parsing in Python has tests; the page itself has none (per the user, for now).

## Approaches considered

- Data in the `Product` model (chosen): one place for what the store says, reused by any
  report format.
- A separate fetch only for the HTML page: would read the store twice and split product
  knowledge in two.
