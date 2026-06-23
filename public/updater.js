const $ = (id) => document.getElementById(id);
const number = (value) => (value == null ? "-" : new Intl.NumberFormat("en-IN").format(value));

let statusTimer = null;

async function api(path, options) {
  const res = await fetch(path, options);
  const payload = await res.json();
  if (!res.ok) throw new Error(payload.error || res.statusText);
  return payload;
}

function renderStatus(status) {
  $("dbPath").textContent = status.db_path || "-";
  $("productCount").textContent = number(status.product_count);
  $("newProducts").textContent = number(status.new_products || 0);
  $("detailsUpdated").textContent = number(status.details_updated || 0);
  $("unchangedTouched").textContent = number(status.unchanged_touched || 0);

  const running = status.state === "updating" || status.update_running;
  const hasMessage = Boolean(status.message);
  $("updateProgress").classList.toggle("hidden", !running && !hasMessage);
  $("statusTitle").textContent = running ? "Updating" : status.state === "error" ? "Update failed" : "Update complete";
  $("statusMessage").textContent = status.message || "Choose a CSV file or path.";

  const progress = status.total_bytes ? Math.min(100, (status.bytes_read / status.total_bytes) * 100) : 0;
  $("updateProgressBar").style.width = `${progress}%`;
  $("progressPct").textContent = `${Math.round(progress)}%`;
  $("startUpdateBtn").disabled = running;

  if (running && !statusTimer) {
    statusTimer = setInterval(refreshStatus, 1500);
  }
  if (!running && statusTimer) {
    clearInterval(statusTimer);
    statusTimer = null;
  }
}

async function refreshStatus() {
  renderStatus(await api("/api/update-status"));
}

$("updateForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const formData = new FormData();
  const file = $("csvFile").files[0];
  const csvPath = $("csvPath").value.trim();
  if (file) formData.set("csv_file", file);
  if (csvPath) formData.set("csv_path", csvPath);
  if (!file && !csvPath) {
    $("statusMessage").textContent = "Upload a CSV file or enter a local CSV path.";
    $("updateProgress").classList.remove("hidden");
    return;
  }

  $("startUpdateBtn").disabled = true;
  try {
    const payload = await api("/api/update-products", { method: "POST", body: formData });
    renderStatus(payload.status);
    if (!payload.started) {
      $("statusMessage").textContent = "An update is already running.";
      $("updateProgress").classList.remove("hidden");
    }
  } catch (error) {
    $("statusTitle").textContent = "Update failed";
    $("statusMessage").textContent = error.message;
    $("updateProgress").classList.remove("hidden");
    $("startUpdateBtn").disabled = false;
  }
});

refreshStatus();
