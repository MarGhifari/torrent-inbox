(() => {
  "use strict";

  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const fileInput = document.querySelector("#torrent_file");
  const fileName = document.querySelector("[data-file-name]");

  if (fileInput && fileName) {
    fileInput.addEventListener("change", () => {
      fileName.textContent = fileInput.files?.[0]?.name || "No file selected";
    });
  }

  document.querySelectorAll("[data-time]").forEach((element) => {
    const value = element.dataset.time;
    if (!value) return;
    const date = new Date(value);
    if (!Number.isNaN(date.valueOf())) {
      element.textContent = date.toLocaleString();
    }
  });

  document.querySelectorAll("[data-test-integration]").forEach((button) => {
    button.addEventListener("click", async () => {
      const result = document.querySelector("[data-test-result]");
      const integration = button.dataset.testIntegration;
      button.disabled = true;
      if (result) {
        result.className = "test-result pending";
        result.textContent = `Testing ${integration}…`;
      }
      try {
        const response = await fetch(`/api/integrations/test/${integration}`, {
          method: "POST",
          headers: { "X-CSRF-Token": csrfToken },
        });
        const body = await response.json();
        if (!response.ok) throw new Error(body.detail || "Connection test failed.");
        if (result) {
          result.className = "test-result success";
          result.textContent = body.message;
        }
      } catch (error) {
        if (result) {
          result.className = "test-result error";
          result.textContent = error.message;
        }
      } finally {
        button.disabled = false;
      }
    });
  });

  const dashboard = document.querySelector("[data-dashboard]");
  if (!dashboard) return;

  const updateCard = (download) => {
    const card = document.querySelector(`[data-download-id="${CSS.escape(download.id)}"]`);
    if (!card) return;
    const state = card.querySelector('[data-field="state"]');
    const progress = card.querySelector('[data-field="progress"]');
    const progressText = card.querySelector('[data-field="progress-text"]');
    const speed = card.querySelector('[data-field="speed"]');
    const eta = card.querySelector('[data-field="eta"]');
    if (state) {
      state.textContent = download.state;
      state.className = `status-pill state-${download.state}`;
    }
    if (progress) progress.value = download.progress;
    if (progressText) progressText.textContent = `${download.progress.toFixed(1)}%`;
    if (speed) speed.textContent = download.download_speed_display;
    if (eta) eta.textContent = `ETA ${download.eta_display}`;
  };

  const poll = async () => {
    if (document.hidden) return;
    try {
      const response = await fetch("/api/downloads", {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) return;
      const body = await response.json();
      body.downloads.forEach(updateCard);
    } catch (_) {
      // The next interval retries. Avoid distracting the user for a transient outage.
    }
  };

  window.setInterval(poll, 5000);
})();

