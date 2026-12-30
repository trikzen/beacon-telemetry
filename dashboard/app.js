(function () {
  "use strict";

  // ---- settings ----
  const MAX_FEED_ROWS = 50;     // rows shown in the live feed
  const HISTORY_LIMIT = 200;    // events fetched when the page opens
  const MAX_STORED = 1000;      // events kept in memory
  const MAX_POINTS = 100;       // points per line on a chart
  const MAX_CATEGORIES = 8;     // text fields with more distinct values get no chart
  const MIN_WINDOW_MS = 10000;  // shortest time span a line chart will show
  const MIN_GAP_MS = 30000;     // a pause longer than this (and 5x the usual interval) starts a new run
  const GAP_FACTOR = 5;         // a device that is silent for this long is also shown as offline
  const USUAL_MS = 60000;       // assumed time between readings until a device has sent two
  const RECONNECT_MS = 2000;
  const SIGNED_OUT = 4401;      // the server's WebSocket close code for "not signed in"
  const PALETTE = [
    "#3b82f6", "#f59e0b", "#10b981", "#ef4444",
    "#8b5cf6", "#14b8a6", "#ec4899", "#84cc16",
  ];

  // How a device's newest reading was sent: the icon on its card
  const TRANSPORTS = {
    wifi: { label: "Wi-Fi", path: "M1.5 6.2a9.5 9.5 0 0 1 13 0M4 9a6 6 0 0 1 8 0M6.4 11.6a2.5 2.5 0 0 1 3.2 0M8 13.6v.1" },
    usb: { label: "USB", path: "M5.5 6V1.5h5V6M3.5 6h9v4a2 2 0 0 1-2 2h-5a2 2 0 0 1-2-2zM8 12v3" },
  };

  // ---- page elements ----
  const $ = (id) => document.getElementById(id);
  const statusEl = $("status");
  const themeToggle = $("themeToggle");
  const clearBtn = $("clearBtn");
  const filterEl = $("deviceFilter");
  const deviceListEl = $("deviceList");
  const noDevicesEl = $("noDevices");
  const chartsEl = $("charts");
  const chartsEmptyEl = $("chartsEmpty");
  const chartsNoticeEl = $("chartsNotice");
  const feedMetaEl = $("feedMeta");
  const rowsEl = $("rows");
  const emptyFeedEl = $("emptyFeed");
  const demoBannerEl = $("demoBanner");

  const wantsDemo = new URLSearchParams(location.search).get("demo") === "1";
  let demoView = false;         // true while showing the public demo instead of an account
  let ownDevices = false;       // true while showing a signed-in user's own devices

  const hasChart = typeof Chart !== "undefined";

  // ---- state ----
  const eventsById = new Map();
  let events = [];                    // sorted oldest to newest (by id)
  let selectedDevice = "all";
  const devices = new Map();          // device id -> its reading count, newest reading and recent times
  const deviceColors = new Map();     // device id -> colour
  const deviceUI = new Map();         // device id -> its elements in the sidebar
  const chartUI = new Map();          // chart key -> { chart, card, kind }
  let deviceIdsKey = "";
  let clearedUpToId = 0;              // events with an id at or below this were cleared from view
  let connected = false;              // the live connection is open
  let caughtUp = false;               // history was loaded since the live connection opened

  function colorFor(deviceId) {
    if (!deviceColors.has(deviceId)) {
      deviceColors.set(deviceId, PALETTE[deviceColors.size % PALETTE.length]);
    }
    return deviceColors.get(deviceId);
  }

  // ---- data ----
  function ingest(list) {
    let outOfOrder = false;
    for (const e of list) {
      if (!e || typeof e.id !== "number" || e.id <= clearedUpToId || eventsById.has(e.id)) continue;  // skip duplicates and cleared events
      eventsById.set(e.id, e);
      if (events.length && events[events.length - 1].id > e.id) outOfOrder = true;
      events.push(e);
      colorFor(e.device_id);
      noteDevice(e);
    }
    if (outOfOrder) events.sort((a, b) => a.id - b.id);
    if (events.length > MAX_STORED) {
      const dropped = events.splice(0, events.length - MAX_STORED);
      dropped.forEach((e) => eventsById.delete(e.id));
    }
  }

  // Kept apart from the events, so a quiet device stays listed after its events are dropped.
  function noteDevice(e) {
    let d = devices.get(e.device_id);
    if (!d) {
      d = { count: 0, last: 0, newestId: 0, transport: "wifi", times: [] };
      devices.set(e.device_id, d);
    }
    d.count += 1;
    d.last = Math.max(d.last, seenMs(e) || 0);
    if (e.id > d.newestId) {
      d.newestId = e.id;
      d.transport = e.transport;
    }
    const time = Date.parse(e.timestamp);
    if (!Number.isNaN(time)) d.times = [...d.times, time].sort((a, b) => a - b).slice(-10);
  }

  // Offline: silent for much longer than the device's usual time between readings.
  function isOffline(d) {
    if (!connected || !caughtUp) return false;   // the dashboard may be the one that is cut off
    const usual = d.times.length > 1 ? medianStep(d.times) : USUAL_MS;
    return Date.now() - d.last > Math.max(MIN_GAP_MS, GAP_FACTOR * usual);
  }

  // The usual (median) step between times that are sorted oldest to newest
  function medianStep(times) {
    const steps = times.slice(1).map((t, i) => t - times[i]).sort((a, b) => a - b);
    return steps[Math.floor(steps.length / 2)];
  }

  function visibleEvents() {
    return selectedDevice === "all"
      ? events
      : events.filter((e) => e.device_id === selectedDevice);
  }

  function seenMs(e) {
    const t = Date.parse(e.received_at);
    return Number.isNaN(t) ? Date.parse(e.timestamp) : t;
  }

  function ago(ms) {
    const s = Math.max(0, Math.round((Date.now() - ms) / 1000));
    if (s < 5) return "just now";
    if (s < 60) return s + "s ago";
    const m = Math.floor(s / 60);
    if (m < 60) return m + "m ago";
    const h = Math.floor(m / 60);
    if (h < 24) return h + "h ago";
    return Math.floor(h / 24) + "d ago";
  }

  function setTransport(icon, name) {
    if (icon.dataset.transport === name) return;
    icon.dataset.transport = name;
    const transport = TRANSPORTS[name];
    icon.setAttribute("aria-label", transport.label);
    icon.querySelector("title").textContent = "Last reading came over " + transport.label;
    icon.querySelector("path").setAttribute("d", transport.path);
  }

  function formatClock(ms) {
    return new Date(ms).toLocaleTimeString();
  }

  // ---- rendering: rendering is batched, so a burst of events draws only once ----
  let renderScheduled = false;
  const nextFrame = window.requestAnimationFrame || ((fn) => setTimeout(fn, 16));

  function scheduleRender() {
    if (renderScheduled) return;
    renderScheduled = true;
    nextFrame(() => {
      renderScheduled = false;
      render();
    });
  }

  function render() {
    renderDevices();
    renderFeed();
    renderCharts();
  }

  function setFilter(value) {
    selectedDevice = value;
    filterEl.value = value;
    scheduleRender();
  }

  // Devices (sidebar + filter dropdown)
  function renderDevices() {
    const ids = [...devices.keys()].sort();
    noDevicesEl.hidden = ids.length > 0;

    for (const id of ids) {
      let ui = deviceUI.get(id);
      if (!ui) {
        const li = document.createElement("li");
        const button = document.createElement("button");
        button.type = "button";
        button.className = "device";
        const swatch = document.createElement("span");
        swatch.className = "swatch";
        swatch.style.backgroundColor = colorFor(id);
        const text = document.createElement("span");
        const nameEl = document.createElement("span");
        nameEl.className = "device-name";
        nameEl.textContent = id;          // textContent: device data is untrusted
        const metaEl = document.createElement("span");
        metaEl.className = "device-meta";
        text.append(nameEl, metaEl);
        const svg = "http://www.w3.org/2000/svg";
        const icon = document.createElementNS(svg, "svg");
        icon.setAttribute("class", "transport");
        icon.setAttribute("viewBox", "0 0 16 16");
        icon.setAttribute("role", "img");
        icon.append(document.createElementNS(svg, "title"), document.createElementNS(svg, "path"));
        button.append(swatch, text, icon);
        button.addEventListener("click", () => {
          setFilter(selectedDevice === id ? "all" : id);
        });
        li.appendChild(button);
        ui = { li, button, metaEl, icon };
        deviceUI.set(id, ui);
      }
      const d = devices.get(id);
      const offline = isOffline(d);
      ui.metaEl.textContent = offline
        ? "Offline · last seen " + ago(d.last)
        : d.count + (d.count === 1 ? " event" : " events") + " · " + ago(d.last);
      ui.button.classList.toggle("offline", offline);
      setTransport(ui.icon, d.transport);
      ui.button.classList.toggle("active", selectedDevice === id);
    }

    // Rebuild the list and dropdown only when the set of devices changes.
    const key = ids.join("|");
    if (key !== deviceIdsKey) {
      deviceIdsKey = key;
      deviceListEl.replaceChildren(...ids.map((id) => deviceUI.get(id).li));
      const options = [new Option("All devices", "all"), ...ids.map((id) => new Option(id, id))];
      filterEl.replaceChildren(...options);
      filterEl.value = selectedDevice;
    }
  }

  // Live feed table
  function rowFor(e) {
    const tr = document.createElement("tr");
    const values = [
      formatClock(Date.parse(e.timestamp)),
      e.device_id,
      e.sequence,
      e.event_type,
      JSON.stringify(e.data),
    ];
    values.forEach((value, i) => {
      const td = document.createElement("td");
      td.textContent = value;
      if (i === 4) td.className = "data";
      tr.appendChild(td);
    });
    return tr;
  }

  function renderFeed() {
    const list = visibleEvents();
    const rows = [];
    for (let i = list.length - 1; i >= 0 && rows.length < MAX_FEED_ROWS; i--) {
      rows.push(rowFor(list[i]));
    }
    rowsEl.replaceChildren(...rows);
    emptyFeedEl.hidden = list.length > 0;
    feedMetaEl.textContent = list.length
      ? "Showing the latest " + rows.length + " of " + list.length + " events loaded."
      : "";
  }

  // Charts: the type of chart is chosen from the type of each field in the data.
  //   number field          -> line chart (one line per device)
  //   text field, few values -> bar chart of counts (for example "state")
  //
  // A chart shows only the current "run": if there was a long pause in its data, everything
  // before the pause is left out, so new data starts a fresh chart instead of being joined
  // to old data by a long line. Older events are still in the live feed.
  function runStart(times) {
    const xs = [...new Set(times)].sort((a, b) => a - b);
    if (xs.length < 2) return xs.length ? xs[0] : 0;
    const steps = [];
    for (let i = 1; i < xs.length; i++) steps.push(xs[i] - xs[i - 1]);
    const sorted = [...steps].sort((a, b) => a - b);
    const median = sorted[Math.floor(sorted.length / 2)];
    const gap = Math.max(MIN_GAP_MS, GAP_FACTOR * median);
    for (let i = steps.length - 1; i >= 0; i--) {
      if (steps[i] > gap) return xs[i + 1];   // the newest pause: the run starts right after it
    }
    return xs[0];
  }

  function collectSpecs(list) {
    const specs = new Map();
    for (const e of list) {
      let x = Date.parse(e.timestamp);
      if (Number.isNaN(x)) x = seenMs(e);
      if (Number.isNaN(x)) continue;
      for (const [field, value] of Object.entries(e.data || {})) {
        let kind = null;
        if (typeof value === "number" && Number.isFinite(value)) kind = "line";
        else if (typeof value === "string" || typeof value === "boolean") kind = "bar";
        if (!kind) continue;

        const key = e.event_type + "|" + field + "|" + kind;
        let spec = specs.get(key);
        if (!spec) {
          spec = {
            key,
            kind,
            title: e.event_type + " · " + field,
            entries: [],
            devices: new Map(),
            counts: new Map(),
            hidden: 0,
          };
          specs.set(key, spec);
        }
        spec.entries.push({ x, device: e.device_id, value });
      }
    }

    const result = [];
    for (const spec of specs.values()) {
      const start = runStart(spec.entries.map((en) => en.x));
      for (const en of spec.entries) {
        if (en.x < start) { spec.hidden += 1; continue; }
        if (spec.kind === "line") {
          if (!spec.devices.has(en.device)) spec.devices.set(en.device, []);
          spec.devices.get(en.device).push({ x: en.x, y: en.value });
        } else {
          const label = String(en.value);
          spec.counts.set(label, (spec.counts.get(label) || 0) + 1);
        }
      }
      if (spec.kind === "bar" && spec.counts.size > MAX_CATEGORIES) continue;
      for (const [id, points] of spec.devices) {
        points.sort((a, b) => a.x - b.x);              // draw each line left to right
        spec.devices.set(id, points.slice(-MAX_POINTS));
      }
      result.push(spec);
    }
    return result.sort((a, b) => a.key.localeCompare(b.key));
  }

  function themeColors() {
    const styles = getComputedStyle(document.documentElement);
    return {
      text: styles.getPropertyValue("--muted").trim() || "#666",
      grid: styles.getPropertyValue("--grid").trim() || "rgba(0,0,0,0.1)",
    };
  }

  function applyChartTheme(chart) {
    const colors = themeColors();
    for (const axis of Object.values(chart.options.scales)) {
      axis.ticks.color = colors.text;
      axis.grid.color = colors.grid;
    }
    chart.options.plugins.legend.labels.color = colors.text;
  }

  function chartOptions(kind) {
    const options = {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      plugins: { legend: { labels: {} }, tooltip: {} },
      scales: { x: { ticks: {}, grid: {} }, y: { ticks: {}, grid: {} } },
    };
    if (kind === "line") {
      options.interaction = { mode: "nearest", intersect: false };
      options.scales.x.type = "linear";
      options.scales.x.ticks.maxTicksLimit = 6;
      options.scales.x.ticks.callback = (value) => formatClock(value);
      options.plugins.tooltip.callbacks = {
        title: (items) => (items.length ? formatClock(items[0].parsed.x) : ""),
      };
    } else {
      options.scales.y.beginAtZero = true;
      options.scales.y.ticks.precision = 0;
      options.plugins.legend.display = false;
    }
    return options;
  }

  function createChart(spec) {
    const card = document.createElement("div");
    card.className = "card";
    const title = document.createElement("h3");
    title.textContent = spec.title;
    const box = document.createElement("div");
    box.className = "chart-box";
    const canvas = document.createElement("canvas");
    box.appendChild(canvas);
    const note = document.createElement("p");
    note.className = "chart-note";
    note.hidden = true;
    card.append(title, box, note);
    chartsEl.appendChild(card);

    const chart = new Chart(canvas, {
      type: spec.kind === "line" ? "line" : "bar",
      data: { datasets: [] },
      options: chartOptions(spec.kind),
    });
    applyChartTheme(chart);
    const ui = { chart, card, note, kind: spec.kind };
    chartUI.set(spec.key, ui);
    return ui;
  }

  function updateChart(ui, spec) {
    const chart = ui.chart;
    ui.note.hidden = spec.hidden === 0;
    if (spec.hidden) {
      ui.note.textContent = "Showing the latest run. " + spec.hidden +
        (spec.hidden === 1 ? " earlier reading is" : " earlier readings are") +
        " hidden after a pause in the data (still in the live feed).";
    }
    if (spec.kind === "line") {
      const datasets = [...spec.devices].map(([id, points]) => ({
        label: id,
        data: points,
        borderColor: colorFor(id),
        backgroundColor: colorFor(id),
        borderWidth: 2,
        pointRadius: 2,
        tension: 0,          // straight lines: curves overshoot when readings share a timestamp
      }));
      chart.data.datasets = datasets;
      chart.options.plugins.legend.display = datasets.length > 1;

      // Always show at least a 10 second window ending at the newest reading,
      // so a chart with one or two points does not get a huge time axis.
      const xs = datasets.flatMap((d) => d.data.map((p) => p.x));
      if (xs.length) {
        const newest = Math.max(...xs);
        const span = Math.max(newest - Math.min(...xs), MIN_WINDOW_MS);
        chart.options.scales.x.min = newest - span;
        chart.options.scales.x.max = newest + span * 0.02;
      }
    } else {
      const labels = [...spec.counts.keys()];
      chart.data.labels = labels;
      chart.data.datasets = [{
        label: "count",
        data: labels.map((label) => spec.counts.get(label)),
        backgroundColor: labels.map((_, i) => PALETTE[i % PALETTE.length]),
      }];
    }
    chart.update("none");
  }

  function renderCharts() {
    if (!hasChart) return;
    const specs = collectSpecs(visibleEvents());
    chartsEmptyEl.hidden = specs.length > 0;

    const wanted = new Set(specs.map((s) => s.key));
    for (const [key, ui] of chartUI) {
      if (!wanted.has(key)) {
        ui.chart.destroy();
        ui.card.remove();
        chartUI.delete(key);
      }
    }
    for (const spec of specs) {
      updateChart(chartUI.get(spec.key) || createChart(spec), spec);
    }
  }

  // ---- clear ----
  // Clears the feed, charts and device list on this page only. Nothing is deleted from the
  // database, and reloading the page brings the recent history back.
  function clearView() {
    if (events.length) clearedUpToId = Math.max(clearedUpToId, events[events.length - 1].id);
    events = [];
    eventsById.clear();
    devices.clear();
    selectedDevice = "all";
    filterEl.value = "all";
    render();
  }

  clearBtn.addEventListener("click", clearView);

  // ---- dark mode ----
  function currentTheme() {
    return document.documentElement.dataset.theme === "dark" ? "dark" : "light";
  }

  function setTheme(theme, save) {
    document.documentElement.dataset.theme = theme;
    if (save) {
      try { localStorage.setItem("theme", theme); } catch (err) { /* storage blocked */ }
    }
    themeToggle.textContent = theme === "dark" ? "Light mode" : "Dark mode";
    themeToggle.setAttribute("aria-pressed", String(theme === "dark"));
    for (const ui of chartUI.values()) {
      applyChartTheme(ui.chart);
      ui.chart.update("none");
    }
  }

  themeToggle.addEventListener("click", () => {
    setTheme(currentTheme() === "dark" ? "light" : "dark", true);
  });

  // Follow the system theme live, but only until you pick one yourself.
  try {
    window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", (ev) => {
      let saved = null;
      try { saved = localStorage.getItem("theme"); } catch (err) { /* ignore */ }
      if (!saved) setTheme(ev.matches ? "dark" : "light", false);
    });
  } catch (err) { /* matchMedia not available */ }

  filterEl.addEventListener("change", () => setFilter(filterEl.value));

  // ---- connection ----
  function setStatus(live) {
    connected = live;
    statusEl.textContent = live ? "Live" : "Disconnected: retrying...";
    statusEl.classList.toggle("live", live);
  }

  // Ask the server whether it is running in demo mode, and say so on the page.
  async function checkDemo() {
    try {
      const response = await fetch("/health");
      if (!response.ok) return;
      const info = await response.json();
      demoBannerEl.hidden = info.demo !== true;
    } catch (err) { /* no banner if the server cannot be reached */ }
  }

  async function loadHistory() {
    try {
      const response = await fetch("/events?limit=" + HISTORY_LIMIT + (demoView ? "&demo=1" : ""));
      if (response.status === 401) return location.reload();   // the session ended: show the login page
      if (!response.ok) throw new Error("HTTP " + response.status);
      ingest(await response.json());
      caughtUp = true;
      scheduleRender();
      await loadQuietDevices();
    } catch (err) {
      console.warn("Could not load history:", err);
    }
  }

  // Busy devices can fill the whole history. Fetch the last readings of any device it left out,
  // so an offline device does not disappear from the list when the page is reloaded.
  async function loadQuietDevices() {
    const ids = ownDevices
      ? (await api("/devices")).map((device) => device.device_id)
      : (await api("/health")).demo_devices;      // empty unless demo mode is on
    const quiet = ids.filter((id) => !devices.has(id));
    for (const id of quiet) {
      ingest(await api("/events?limit=10&device_id=" + encodeURIComponent(id) + (demoView ? "&demo=1" : "")));
    }
    if (quiet.length) scheduleRender();
  }

  function connect() {
    const protocol = location.protocol === "https:" ? "wss" : "ws";
    let socket;
    try {
      socket = new WebSocket(protocol + "://" + location.host + "/ws" + (demoView ? "?demo=1" : ""));
    } catch (err) {
      setTimeout(connect, RECONNECT_MS);
      return;
    }
    socket.onopen = () => {
      setStatus(true);
      caughtUp = false;
      loadHistory();      // fill in anything missed while disconnected
    };
    socket.onclose = (ev) => {
      if (ev.code === SIGNED_OUT) return location.reload();
      setStatus(false);
      setTimeout(connect, RECONNECT_MS);
    };
    socket.onmessage = (message) => {
      try {
        const payload = JSON.parse(message.data);
        if (payload.type === "event") {
          ingest([payload.event]);
          noteFirstReading(payload.event.device_id);
          scheduleRender();
        }
      } catch (err) {
        console.error("Bad message from server", err);
      }
    };
  }

  // ---- accounts ----
  function showLogin(info) {
    $("loginPage").hidden = false;
    $("signInMain").href = info.login_url;
    $("seeDemo").hidden = $("demoHint").hidden = !info.demo;
    const problem = {
      failed: "Sign-in didn't work. Please try again.",
      cancelled: "Sign-in was cancelled.",
    }[new URLSearchParams(location.search).get("login")];
    if (problem) {
      $("loginError").textContent = problem;
      $("loginError").hidden = false;
      history.replaceState(null, "", "/");   // so a reload does not repeat the message
    }
  }

  function showAccount(info) {
    $("demoViewBanner").hidden = !demoView;
    $("viewDemo").hidden = demoView || !info.demo;
    $("signInTop").hidden = Boolean(info.user);
    $("signInTop").href = info.login_url;
    $("account").hidden = !info.user;
    if (info.user) $("accountName").textContent = info.user.name;
    ownDevices = Boolean(info.user) && !demoView;
    if (ownDevices) {
      $("devicesTitle").textContent = "Your devices";
      noDevicesEl.textContent = "No readings yet. Add a device to start.";
      $("addDeviceBtn").hidden = false;
    }
  }

  $("signOutBtn").addEventListener("click", async () => {
    try {
      const response = await fetch("/auth/logout", { method: "POST" });
      if (response.ok) location.href = "/";
    } catch (err) {
      console.warn("Could not sign out:", err);
    }
  });

  // ---- your devices ----
  let waitingFor = null;        // the device just added, until its first reading arrives

  async function api(path, options) {
    const response = await fetch(path, options);
    if (response.status === 401) location.reload();
    const body = response.status === 204 ? null : await response.json();
    if (!response.ok) {
      throw new Error(typeof body.detail === "string" ? body.detail : "That didn't work. Please try again.");
    }
    return body;
  }

  function showDeviceError(err) {
    $("deviceError").textContent = err ? err.message : "";
    $("deviceError").hidden = !err;
  }

  async function listOwnDevices() {
    const list = await api("/devices");
    $("ownDevices").hidden = list.length === 0;
    $("ownDeviceList").replaceChildren(...list.map((device) => {
      const li = document.createElement("li");
      const name = document.createElement("span");
      name.textContent = device.device_id;
      const button = document.createElement("button");
      button.type = "button";
      button.className = "btn";
      button.textContent = "Remove";
      button.setAttribute("aria-label", "Remove " + device.device_id);
      button.addEventListener("click", async () => {
        // A second click confirms, because the device has to be set up again afterwards.
        if (button.textContent === "Remove") {
          button.textContent = "Confirm remove";
          return;
        }
        try {
          await api("/devices/" + device.id, { method: "DELETE" });
          if (waitingFor === device.device_id) {
            waitingFor = null;
            $("newDevice").hidden = true;
          }
          await listOwnDevices();
        } catch (err) { showDeviceError(err); }
      });
      li.append(name, button);
      return li;
    }));
  }

  function noteFirstReading(deviceId) {
    if (deviceId !== waitingFor) return;
    waitingFor = null;
    $("firstReading").textContent = "First reading received. It's connected!";
  }

  $("addDeviceBtn").addEventListener("click", () => {
    waitingFor = null;
    showDeviceError(null);
    $("newDevice").hidden = true;
    $("newKey").textContent = "";
    $("deviceDialog").showModal();
    listOwnDevices().catch(showDeviceError);
  });

  $("deviceForm").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    showDeviceError(null);
    try {
      const added = await api("/devices", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ device_id: $("deviceName").value }),
      });
      waitingFor = added.device_id;
      $("deviceName").value = "";
      $("newDeviceTitle").textContent = added.device_id + " is ready to connect.";
      $("newDeviceId").textContent = added.device_id;
      $("newKey").textContent = added.key;
      $("copyKeyBtn").textContent = "Copy";
      $("postUrl").textContent = location.origin + "/events";
      $("localHint").hidden = !["localhost", "127.0.0.1"].includes(location.hostname);
      $("firstReading").textContent = "Waiting for the first reading...";
      $("newDevice").hidden = false;
      await listOwnDevices();
    } catch (err) { showDeviceError(err); }
  });

  $("copyKeyBtn").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText($("newKey").textContent);
      $("copyKeyBtn").textContent = "Copied";
    } catch (err) {
      getSelection().selectAllChildren($("newKey"));   // no clipboard access: select it to copy by hand
    }
  });

  function startDashboard() {
    $("dashboard").hidden = statusEl.hidden = clearBtn.hidden = false;
    loadHistory();
    connect();
    setInterval(renderDevices, 1000);  // keeps the "last seen" text fresh
    scheduleRender();
  }

  // Ask the server who is signed in, then show the login page or the dashboard.
  async function start() {
    let info;
    try {
      const response = await fetch("/auth/me");
      if (!response.ok) throw new Error("HTTP " + response.status);
      info = await response.json();
    } catch (err) {
      console.warn("Could not reach the server:", err);
      statusEl.hidden = false;
      setStatus(false);
      setTimeout(start, RECONNECT_MS);
      return;
    }
    if (info.accounts) {
      demoView = wantsDemo && info.demo;
      if (!info.user && !demoView) {
        statusEl.hidden = true;
        showLogin(info);
        return;
      }
      showAccount(info);
    } else {
      checkDemo();
    }
    startDashboard();
  }

  // ---- start ----
  if (!hasChart) {
    chartsNoticeEl.hidden = false;
    chartsNoticeEl.textContent =
      "Charts are unavailable: Chart.js could not be loaded (check your internet connection). " +
      "The device list and live feed still work.";
    chartsEmptyEl.hidden = true;
  }
  setTheme(currentTheme(), false);   // sync the button label with the theme already applied
  start();
})();
