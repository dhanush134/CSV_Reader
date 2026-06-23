const state = {
  page: 1,
  pageSize: 60,
  filters: {},
  statusTimer: null,
};

const $ = (id) => document.getElementById(id);
const money = (value, currency = "INR") =>
  value == null ? "-" : new Intl.NumberFormat("en-IN", { style: "currency", currency, maximumFractionDigits: 0 }).format(value);
const number = (value) => (value == null ? "-" : new Intl.NumberFormat("en-IN").format(value));
const pct = (value) => (value == null ? "-" : `${Math.round(value)}%`);

function params(extra = {}) {
  const data = new URLSearchParams();
  Object.entries({ ...state.filters, ...extra }).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") data.set(key, value);
  });
  return data;
}

async function api(path) {
  const res = await fetch(path);
  if (!res.ok) throw new Error((await res.json()).error || res.statusText);
  return res.json();
}

function syncInputs() {
  $("searchInput").value = state.filters.q || "";
  $("minRating").value = state.filters.min_rating || "";
  $("minDiscount").value = state.filters.min_discount || "";
  $("minPrice").value = state.filters.min_price || "";
  $("maxPrice").value = state.filters.max_price || "";
  $("sortSelect").value = state.filters.sort || "rating_desc";
}

function readInputs() {
  state.filters.q = $("searchInput").value.trim();
  state.filters.min_rating = $("minRating").value;
  state.filters.min_discount = $("minDiscount").value;
  state.filters.min_price = $("minPrice").value;
  state.filters.max_price = $("maxPrice").value;
  state.filters.sort = $("sortSelect").value;
  state.page = 1;
  render();
}

function setFilter(key, value) {
  if (state.filters[key] === String(value)) {
    delete state.filters[key];
  } else {
    state.filters[key] = String(value);
  }
  state.page = 1;
  syncInputs();
  render();
}

function clearFilters() {
  state.filters = {};
  state.page = 1;
  syncInputs();
  render();
}

function renderChips() {
  const labels = {
    category_l1: "Dept",
    category_l2: "Category",
    category_l3: "Type",
    vendor: "Brand",
    gender: "Gender",
    performance: "Signal",
    available: "Available",
    min_rating: "Rating",
    min_discount: "Discount",
    min_price: "Min",
    max_price: "Max",
    q: "Search",
  };
  const chips = Object.entries(state.filters)
    .filter(([key, value]) => value && key !== "sort")
    .map(([key, value]) => `<span class="chip">${labels[key] || key}: ${escapeHtml(value)}</span>`);
  $("activeFilters").innerHTML = chips.join("");
}

function renderMetrics(summary = {}) {
  const items = [
    ["Products", number(summary.products)],
    ["Brands", number(summary.vendors)],
    ["Departments", number(summary.departments)],
    ["Avg price", money(summary.avg_price)],
    ["Avg rating", summary.avg_rating == null ? "-" : summary.avg_rating.toFixed(2)],
    ["Avg discount", pct(summary.avg_discount)],
  ];
  $("metrics").innerHTML = items
    .map(([label, value]) => `<div class="metric"><span>${label}</span><strong>${value}</strong></div>`)
    .join("");
}

function renderFacet(id, rows, key) {
  const selected = state.filters[key];
  const html = rows.length
    ? rows
        .map(
          (row) => `
          <button class="facet-item ${selected === String(row.value) ? "active" : ""}" type="button" data-key="${key}" data-value="${escapeAttr(row.value)}">
            <span class="facet-name">${escapeHtml(row.value)}</span>
            <span class="facet-count">${number(row.count)}</span>
          </button>`
        )
        .join("")
    : `<p class="empty">No values</p>`;
  $(id).innerHTML = html;
}

function renderProducts(payload) {
  $("resultCount").textContent = `${number(payload.total)} matching products`;
  const pages = Math.max(Math.ceil(payload.total / payload.page_size), 1);
  $("pageInfo").textContent = `${payload.page} / ${pages}`;
  $("prevBtn").disabled = payload.page <= 1;
  $("nextBtn").disabled = payload.page >= pages;

  if (!payload.items.length) {
    $("productGrid").innerHTML = `<p class="empty">No products match these filters.</p>`;
    return;
  }
  $("productGrid").innerHTML = payload.items
    .map(
      (item) => `
      <button class="product" type="button" data-row="${item.source_row}">
        <img src="${escapeAttr(item.picture)}" alt="" loading="lazy" onerror="this.style.visibility='hidden'" />
        <div>
          <h3>${escapeHtml(item.name || "Untitled product")}</h3>
          <div class="product-meta">
            <span>${escapeHtml(item.vendor || "Unknown brand")}</span>
            <span>${escapeHtml([item.category_l1, item.category_l2, item.category_l3].filter(Boolean).join(" / "))}</span>
            <span>${item.user_rating ? `★ ${item.user_rating.toFixed(1)}` : "No rating"} · ${number(item.rating_count)} ratings</span>
          </div>
          <div class="price">${money(item.price, item.currency || "INR")}${item.oldprice ? `<span class="old-price">${money(item.oldprice, item.currency || "INR")}</span>` : ""}</div>
          ${item.discount_pct ? `<span class="tag">${pct(item.discount_pct)} off</span>` : ""}
        </div>
      </button>`
    )
    .join("");
}

async function render() {
  renderChips();
  const query = params({ page: state.page, page_size: state.pageSize });
  const [facets, products] = await Promise.all([api(`/api/facets?${query}`), api(`/api/products?${query}`)]);
  renderMetrics(facets.summary);
  renderFacet("category_l1", facets.category_l1, "category_l1");
  renderFacet("category_l2", facets.category_l2, "category_l2");
  renderFacet("category_l3", facets.category_l3, "category_l3");
  renderFacet("vendor", facets.vendor, "vendor");
  renderFacet("gender", facets.gender, "gender");
  renderFacet("performance", facets.performance, "performance");
  renderProducts(products);
}

async function checkStatus() {
  const status = await api("/api/status");
  const panel = $("importPanel");
  const importing = status.state === "importing" || status.import_running;
  panel.classList.toggle("hidden", !importing && status.state === "ready");
  $("importMessage").textContent = status.message || status.state;
  const progress = status.total_bytes ? Math.min(100, (status.bytes_read / status.total_bytes) * 100) : 0;
  $("progressBar").style.width = `${progress}%`;
  if (status.state === "ready") {
    clearInterval(state.statusTimer);
    state.statusTimer = null;
    await render();
  } else if (!state.statusTimer) {
    state.statusTimer = setInterval(checkStatus, 1500);
  }
}

async function showDetail(rowId) {
  const item = await api(`/api/product/${rowId}`);
  $("detailContent").innerHTML = `
    <div class="detail">
      <img src="${escapeAttr(item.picture)}" alt="" onerror="this.style.visibility='hidden'" />
      <div>
        <h2>${escapeHtml(item.name)}</h2>
        <dl>
          <dt>Brand</dt><dd>${escapeHtml(item.vendor)}</dd>
          <dt>Category</dt><dd>${escapeHtml(item.category_id)}</dd>
          <dt>Price</dt><dd>${money(item.price, item.currency || "INR")} ${item.oldprice ? `from ${money(item.oldprice, item.currency || "INR")}` : ""}</dd>
          <dt>Discount</dt><dd>${pct(item.discount_pct)}</dd>
          <dt>Rating</dt><dd>${item.user_rating ?? "-"} from ${number(item.rating_count)} ratings</dd>
          <dt>Gender</dt><dd>${escapeHtml(item.gender || "-")}</dd>
          <dt>Color</dt><dd>${escapeHtml(item.color || "-")}</dd>
          <dt>Signal</dt><dd>${escapeHtml(item.performance_label || "-")} / ${escapeHtml(item.internal_label || "-")}</dd>
          <dt>Modified</dt><dd>${escapeHtml(item.modified_time || "-")}</dd>
          <dt>Product ID</dt><dd>${escapeHtml(item.product_id || "-")}</dd>
        </dl>
        <p>${escapeHtml(item.description || "")}</p>
        <p><a href="${escapeAttr(item.url)}" target="_blank" rel="noreferrer">Open product URL</a></p>
      </div>
    </div>`;
  $("detailDialog").showModal();
}

function escapeHtml(value = "") {
  return String(value).replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]));
}

function escapeAttr(value = "") {
  return escapeHtml(value);
}

let inputTimer;
["searchInput", "minRating", "minDiscount", "minPrice", "maxPrice"].forEach((id) => {
  $(id).addEventListener("input", () => {
    clearTimeout(inputTimer);
    inputTimer = setTimeout(readInputs, 250);
  });
});
$("sortSelect").addEventListener("change", readInputs);
$("clearBtn").addEventListener("click", clearFilters);
$("reimportBtn").addEventListener("click", async () => {
  await fetch("/api/reimport", { method: "POST" });
  checkStatus();
});
$("prevBtn").addEventListener("click", () => {
  state.page = Math.max(1, state.page - 1);
  render();
});
$("nextBtn").addEventListener("click", () => {
  state.page += 1;
  render();
});
document.body.addEventListener("click", (event) => {
  const facet = event.target.closest(".facet-item");
  if (facet) setFilter(facet.dataset.key, facet.dataset.value);
  const product = event.target.closest(".product");
  if (product) showDetail(product.dataset.row);
});
$("closeDialog").addEventListener("click", () => $("detailDialog").close());

syncInputs();
checkStatus();
