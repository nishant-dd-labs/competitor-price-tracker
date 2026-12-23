# Halden Tool Works: storefront brief

**What it is.** The catalog of a small hand-tool maker, used as a crawl target. Someone
watching a demo should read a price and a stock state in under a second, then spot the
change after a mutation.

**Direction.** A printed trade catalog: item numbers, ruled columns, line drawings and
prices that sit on a common baseline. Items share hairline rules and are never boxed.

**Type.** Charter for names and headings, Gill Sans or Carlito for everything else.
Prices use tabular figures. No web fonts, so the store runs offline.

**Color.** Cool paper, near-black green ink, one bottle-green for brand and actions.
Rust is reserved for "Out of stock" and failures, and always comes with words.

**States.** First load (placeholder rows), page change (current rows dim), out of stock,
empty catalog, failed request with a retry button, first and last page.

**Layout.** One column up to 599px with the drawing beside the text, two columns from
600px, three from 1000px. Checked at 360, 768 and 1440px.

**Rules.** Every color, size and space comes from a token in `static/store.css`.
Touch targets are at least 44px. Focus is always visible. Motion is limited to one
opacity change and is removed under `prefers-reduced-motion`.
