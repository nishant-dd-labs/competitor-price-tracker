const catalog = document.querySelector("#catalog");
const title = document.querySelector("#catalog-title");
const status = document.querySelector("#page-status");
const notice = document.querySelector("#notice");
const noticeText = document.querySelector("#notice-text");
const retry = document.querySelector("#retry");
const previous = document.querySelector("#prev-page");
const next = document.querySelector("#next-page");
const productTemplate = document.querySelector("#product-template");
const placeholderTemplate = document.querySelector("#placeholder-template");

const PLACEHOLDER_ROWS = 6;
let currentPage = 1;
let latestRequest = 0;

function pageFromUrl() {
  const page = Number(new URLSearchParams(location.search).get("page"));
  return Number.isInteger(page) && page > 0 ? page : 1;
}

function buildProduct(product, currency) {
  const item = productTemplate.content.firstElementChild.cloneNode(true);
  const link = item.querySelector(".product-link");
  const stock = item.querySelector(".product-stock");
  const price = new Intl.NumberFormat("en-US", { style: "currency", currency });

  item.querySelector("use").setAttribute("href", `#${product.drawing}`);
  item.querySelector(".product-sku").textContent = product.sku;
  link.textContent = product.title;
  link.href = `/products/${encodeURIComponent(product.sku)}`;
  item.querySelector(".product-spec").textContent = product.spec;
  item.querySelector(".product-price").textContent = price.format(product.price);
  stock.textContent = product.in_stock ? "In stock" : "Out of stock";
  stock.dataset.state = product.in_stock ? "in" : "out";
  return item;
}

function showNotice(message, canRetry) {
  catalog.replaceChildren();
  noticeText.textContent = message;
  retry.hidden = !canRetry;
  notice.hidden = false;
}

async function loadPage(page) {
  const request = ++latestRequest;
  currentPage = page;
  previous.disabled = true;
  next.disabled = true;
  notice.hidden = true;
  catalog.setAttribute("aria-busy", "true");
  if (!catalog.childElementCount) {
    catalog.append(
      ...Array.from({ length: PLACEHOLDER_ROWS }, () => placeholderTemplate.content.cloneNode(true)),
    );
  }

  try {
    const response = await fetch(`/api/products?page=${page}`);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    if (request !== latestRequest) return;

    if (data.products.length) {
      catalog.replaceChildren(...data.products.map((product) => buildProduct(product, data.currency)));
      status.textContent = `Page ${data.page} of ${data.total_pages}`;
    } else {
      showNotice("There are no products on this page.", false);
      status.textContent = "";
    }
    catalog.dataset.page = String(data.page);
    previous.disabled = data.page <= 1;
    next.disabled = data.page >= data.total_pages;
  } catch {
    if (request !== latestRequest) return;
    delete catalog.dataset.page;
    status.textContent = "";
    showNotice("The catalog did not load. Check the connection and try again.", true);
  }
  catalog.setAttribute("aria-busy", "false");
}

async function turnTo(page) {
  history.pushState(null, "", page === 1 ? location.pathname : `?page=${page}`);
  await loadPage(page);
  title.focus({ preventScroll: true });
  scrollTo({ top: 0 });
}

previous.addEventListener("click", () => turnTo(currentPage - 1));
next.addEventListener("click", () => turnTo(currentPage + 1));
retry.addEventListener("click", () => loadPage(currentPage));
addEventListener("popstate", () => loadPage(pageFromUrl()));

loadPage(pageFromUrl());
