(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const roundIdEl = $("round-id");
  const roundStatusEl = $("round-status");
  const roundMetaEl = $("round-meta");
  const archiveStatusEl = $("archive-status");
  const searchResultEl = $("search-result");
  const verifyResultEl = $("verify-result");
  const matchInput = $("match-id");
  const receiptText = $("receipt-text");
  const fileNameEl = $("file-name");
  const gnowebLink = $("gnoweb-link");

  let currentRound = 1;
  let roundData = null;
  let config = null;

  function esc(s) {
    return String(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function getRoundFromPath() {
    const m = window.location.pathname.match(/^\/round\/(\d+)\/?$/);
    if (m) return parseInt(m[1], 10);
    const q = new URLSearchParams(window.location.search).get("round");
    if (q && /^\d+$/.test(q)) return parseInt(q, 10);
    return 1;
  }

  function setActiveRoundLink(epoch) {
    document.querySelectorAll("[data-round-link]").forEach((a) => {
      const n = parseInt(a.getAttribute("data-round-link"), 10);
      if (n === epoch) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    });
  }

  function statusPanel(kind, title, detail) {
    const dot = kind === "ok" ? "ok" : kind === "bad" ? "bad" : kind === "warn" ? "warn" : "";
    return (
      '<div class="status-line">' +
      '<span class="status-dot ' + dot + '" aria-hidden="true"></span>' +
      '<div><p class="status-title">' + esc(title) + '</p>' +
      (detail ? '<p class="status-detail">' + detail + '</p>' : '') +
      '</div></div>'
    );
  }

  function notice(kind, title, detail) {
    return '<div class="notice ' + esc(kind) + '">' +
      '<p class="notice-title">' + esc(title) + '</p>' +
      (detail ? '<p class="notice-detail">' + detail + '</p>' : '') +
      '</div>';
  }

  async function fetchJson(url, options) {
    const res = await fetch(url, options);
    const text = await res.text();
    let data = null;
    try { data = JSON.parse(text); } catch (_) { /* ignore */ }
    if (!data) {
      throw { status: "invalid", message: "Server returned a non-JSON response (" + res.status + ")." };
    }
    return { res, data };
  }

  function fmtOutcome(n) {
    if (n === 1) return "Player A win (1)";
    if (n === 2) return "Player B win (2)";
    if (n === 3) return "Draw (3)";
    return String(n);
  }

  function shortHex(s) {
    if (!s || typeof s !== "string") return "—";
    if (s.length <= 20) return s;
    return s.slice(0, 10) + "…" + s.slice(-8);
  }

  function renderMeta(round) {
    const items = [
      ["Status", round.status],
      ["Results", String(round.count)],
      ["Root", round.root ? '<code class="mono wrap">' + esc(round.root) + '</code>' : '<span class="muted">not sealed</span>'],
      ["Manifest digest", round.manifest_digest ? '<code class="mono wrap">' + esc(round.manifest_digest) + '</code>' : '<span class="muted">not confirmed</span>'],
      ["Sealed height", round.sealed_height || "0"],
      ["Prune after", round.prune_after || "0"],
      ["Pruned height", round.pruned_height && round.pruned_height !== "0" ? round.pruned_height : '<span class="muted">—</span>'],
      ["Epoch", String(round.epoch)],
    ];
    roundMetaEl.innerHTML = items.map(([label, value]) =>
      '<div class="meta-item">' +
      '<span class="meta-label">' + esc(label) + '</span>' +
      '<span class="meta-value' + (String(value).includes('<code') ? '' : '') + '">' + value + '</span>' +
      '</div>'
    ).join('');
  }

  function renderRound(roundPayload) {
    roundData = roundPayload;
    const r = roundPayload.round;
    renderMeta(r);

    const gno = roundPayload.links && roundPayload.links.gnoweb;
    gnowebLink.href = gno || '#';

    let kind = 'warn';
    let title = 'Round status: ' + r.status;
    let detail = '';
    if (r.status === 'pruned') {
      kind = 'ok';
      title = 'Round ' + r.epoch + ' is sealed and pruned';
      detail = 'Raw payload is no longer stored on-chain. The root and count remain available, so receipts can still be verified against on-chain state.';
    } else if (r.status === 'sealed') {
      kind = 'ok';
      title = 'Round ' + r.epoch + ' is sealed';
      detail = 'The round root is committed on-chain. Receipts can be verified against on-chain state.';
    } else if (r.status === 'open') {
      kind = 'warn';
      title = 'Round ' + r.epoch + ' is open';
      detail = 'This round is not sealed yet. Receipts cannot be verified as final round proof until sealing.';
    } else {
      kind = 'warn';
      title = 'Round ' + r.epoch + ' status: ' + r.status;
    }
    roundStatusEl.innerHTML = statusPanel(kind, title, esc(detail));

    const arch = roundPayload.archive || {};
    if (arch.status === 'available') {
      archiveStatusEl.innerHTML = notice('ok', 'Trusted archive copy available', esc(arch.message || '') +
        ' <span class="mono">digest ' + esc(shortHex(arch.manifest_digest || '')) + '</span>');
    } else if (arch.status === 'archive_unavailable') {
      archiveStatusEl.innerHTML = notice('warn', 'Archive copy not available for download', esc(arch.message || 'Receipt download from archive is unavailable for this round.') +
        '<br><span class="notice-detail">You can still verify a receipt file you already have against on-chain state.</span>');
    } else {
      archiveStatusEl.innerHTML = notice('warn', 'Archive status unknown', esc(arch.message || 'No archive information.'));
    }
  }

  function renderRoundError(err) {
    const status = err && err.status ? err.status : 'rpc_unavailable';
    let title = 'Cannot load round from Onyx';
    let detail = err && err.message ? err.message : 'Unknown error.';
    let kind = 'warn';
    if (status === 'rpc_unavailable') {
      title = 'RPC unavailable — cannot verify round status';
      detail = detail + ' The portal does not use cached success state.';
      kind = 'bad';
    } else if (status === 'epoch_missing') {
      title = 'Round not found';
      kind = 'warn';
    } else {
      kind = 'bad';
    }
    roundStatusEl.innerHTML = statusPanel(kind, title, esc(detail));
    roundMetaEl.innerHTML = '';
    archiveStatusEl.innerHTML = notice('warn', 'Archive unavailable', 'Round metadata could not be loaded from the pinned RPC.');
  }

  async function loadRound(epoch) {
    currentRound = epoch;
    roundIdEl.textContent = String(epoch);
    setActiveRoundLink(epoch);
    roundStatusEl.innerHTML = '<p class="loading-line">Loading round status from Onyx…</p>';
    archiveStatusEl.innerHTML = '<p class="loading-line">Checking archive availability…</p>';
    searchResultEl.innerHTML = '';
    try {
      const { data } = await fetchJson('/api/round/' + encodeURIComponent(epoch));
      if (data.status !== 'ok') throw data;
      renderRound(data);
    } catch (e) {
      roundData = null;
      renderRoundError(e.data || e);
    }
  }

  function findMatch(matchId) {
    if (!roundData || !roundData.records) return null;
    const needle = matchId.trim();
    if (!needle) return null;
    return roundData.records.find((r) => r.match_id === needle) || null;
  }

  function renderMatchResult(record) {
    const r = roundData.round;
    const outcomeBadge = record.outcome === 3
      ? '<span class="badge badge-warn">Draw — not qualification-eligible</span>'
      : '<span class="badge badge-ok">Win outcome (claim-eligible by outcome)</span>';
    const canDownload = roundData.archive && roundData.archive.status === 'available';
    const downloadHtml = canDownload
      ? '<div class="download-row">' +
          '<a class="button" href="/api/round/' + esc(r.epoch) + '/receipt/' + esc(record.ordinal) + '/download">Download receipt JSON</a>' +
          '<span class="muted">Receipt is built from the trusted archive copy after digest/root checks.</span>' +
        '</div>'
      : '<div class="download-row"><span class="muted">Receipt download is disabled because a trusted archive copy is not available.</span></div>';

    searchResultEl.innerHTML =
      '<div class="match-card">' +
        '<div class="match-card-head">' +
          '<div>' +
            '<p class="match-title">Match <code>' + esc(record.match_id) + '</code></p>' +
            '<p class="match-sub">Found in round ' + esc(r.epoch) + ' (ordinal ' + esc(record.ordinal) + ').</p>' +
          '</div>' +
          outcomeBadge +
        '</div>' +
        '<dl class="kv">' +
          '<dt>Match ID</dt><dd class="mono">' + esc(record.match_id) + '</dd>' +
          '<dt>Ordinal</dt><dd class="mono">' + esc(record.ordinal) + '</dd>' +
          '<dt>Player A</dt><dd class="mono">' + esc(record.player_a) + '</dd>' +
          '<dt>Player B</dt><dd class="mono">' + esc(record.player_b) + '</dd>' +
          '<dt>Outcome</dt><dd>' + esc(fmtOutcome(record.outcome)) + '</dd>' +
          '<dt>Epoch status</dt><dd>' + esc(r.status) + '</dd>' +
          '<dt>On-chain root</dt><dd class="mono">' + esc(r.root || '') + '</dd>' +
        '</dl>' +
        downloadHtml +
      '</div>';
  }

  function renderMatchNotFound(matchId) {
    const hasArchive = roundData && roundData.archive && roundData.archive.status === 'available';
    if (!roundData) {
      searchResultEl.innerHTML = notice('warn', 'Round not loaded', 'Load a round successfully before searching.');
      return;
    }
    if (!hasArchive) {
      searchResultEl.innerHTML = notice('warn', 'Search unavailable', 'This round has no trusted archive copy available. You can still verify a receipt file you already have.');
      return;
    }
    const ids = (roundData.records || []).map((r) => r.match_id);
    const hint = ids.length ? ' Available match IDs: <code>' + ids.map(esc).join('</code>, <code>') + '</code>.' : '';
    searchResultEl.innerHTML = notice('bad', 'No match found for “' + esc(matchId) + '”', 'Match ID search is exact.' + hint);
  }

  function verifyBanner(kind, icon, title, message, details) {
    const detailsHtml = details ? renderDetails(details) : '';
    return (
      '<div class="verify-banner ' + esc(kind) + '">' +
        '<div class="verify-banner-head">' +
          '<span class="verify-icon" aria-hidden="true">' + esc(icon) + '</span>' +
          '<div>' +
            '<p class="verify-title">' + esc(title) + '</p>' +
            '<p class="verify-message">' + message + '</p>' +
          '</div>' +
        '</div>' +
        detailsHtml +
      '</div>'
    );
  }

  function renderDetails(details) {
    const rows = [];
    const add = (k, v) => { if (v !== undefined && v !== null && v !== '') rows.push([k, String(v)]); };
    add('Verified epoch', details.verified_epoch);
    add('Epoch status', details.epoch_status);
    add('Ordinal', details.ordinal);
    add('Count', details.count);
    add('Root', details.root);
    add('Match ID', details.match_id);
    add('Player A', details.player_a);
    add('Player B', details.player_b);
    add('Outcome', details.outcome_name ? (details.outcome_name + ' (' + details.outcome + ')') : details.outcome);
    if (details.claim_eligible_by_outcome !== undefined) add('Outcome is claim-eligible', details.claim_eligible_by_outcome ? 'yes (winner only; on-chain rules still apply)' : 'no');
    if (details.claim_note) add('Note', details.claim_note);

    const kv = rows.length ? (
      '<div class="verify-details"><dl class="kv">' +
      rows.map(([k,v]) => '<dt>' + esc(k) + '</dt><dd class="' + (k === 'Root' || k === 'Player A' || k === 'Player B' || k === 'Match ID' ? 'mono' : '') + '">' + esc(v) + '</dd>').join('') +
      '</dl></div>'
    ) : '';

    const raw = '<button type="button" class="details-toggle" data-toggle-details="1">Show raw result</button>' +
      '<pre class="raw-details" hidden>' + esc(JSON.stringify(details, null, 2)) + '</pre>';
    return kv + raw;
  }

  function renderVerifyResult(data) {
    const status = data.status;
    let kind = 'neutral', icon = '•', title = status, message = data.message || '';
    if (status === 'valid') {
      kind = 'ok'; icon = '✓'; title = 'Valid proof';
      message = data.message || 'Proof matches the on-chain root for the verified epoch.';
    } else if (status === 'invalid') {
      kind = 'bad'; icon = '✕'; title = 'Invalid receipt/proof';
    } else if (status === 'rpc_unavailable') {
      kind = 'warn'; icon = '!'; title = 'RPC unavailable — cannot verify';
      message = (data.message || 'RPC unavailable.') + ' No cached verification result was used.';
    } else if (status === 'epoch_missing') {
      kind = 'warn'; icon = '?'; title = 'Epoch not found';
    } else if (status === 'not_verifiable') {
      kind = 'warn'; icon = '!'; title = 'Not verifiable';
    } else {
      kind = 'neutral'; icon = '•'; title = 'Verification result: ' + status;
    }
    verifyResultEl.innerHTML = verifyBanner(kind, icon, title, esc(message), data);
    wireDetailsToggle(verifyResultEl);
  }

  function wireDetailsToggle(container) {
    const btn = container.querySelector('[data-toggle-details]');
    const pre = container.querySelector('.raw-details');
    if (!btn || !pre) return;
    btn.addEventListener('click', () => {
      const hidden = pre.hasAttribute('hidden');
      if (hidden) { pre.removeAttribute('hidden'); btn.textContent = 'Hide raw result'; }
      else { pre.setAttribute('hidden', ''); btn.textContent = 'Show raw result'; }
    });
  }

  async function verifyText(text) {
    verifyResultEl.innerHTML = '<p class="loading-line">Verifying against pinned Onyx state…</p>';
    try {
      const { data } = await fetchJson('/api/verify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ receipt_text: text }),
      });
      renderVerifyResult(data);
      return data;
    } catch (e) {
      renderVerifyResult({ status: 'rpc_unavailable', message: (e && e.message) || 'Could not contact the local portal.', verified_epoch: null });
      return null;
    }
  }

  async function verifyExample(name) {
    verifyResultEl.innerHTML = '<p class="loading-line">Running example through verifier…</p>';
    try {
      const { data } = await fetchJson('/api/example/' + encodeURIComponent(name) + '/verify', { method: 'POST' });
      renderVerifyResult(data);
      return data;
    } catch (e) {
      renderVerifyResult({ status: 'rpc_unavailable', message: (e && e.message) || 'Could not contact the local portal.', verified_epoch: null });
      return null;
    }
  }

  async function loadExample(name) {
    try {
      const { data } = await fetchJson('/api/examples');
      const ex = (data.examples || []).find((x) => x.name === name);
      if (!ex) throw new Error('Example not found');
      receiptText.value = ex.receipt_text;
      fileNameEl.textContent = ex.label + ' (loaded)';
      receiptText.focus();
    } catch (e) {
      verifyResultEl.innerHTML = notice('bad', 'Could not load example', e && e.message ? e.message : 'Unknown error');
    }
  }

  function wire() {
    $("refresh-round").addEventListener('click', () => loadRound(currentRound));

    $("search-form").addEventListener('submit', (e) => {
      e.preventDefault();
      const q = matchInput.value.trim();
      if (!q) {
        searchResultEl.innerHTML = notice('warn', 'Enter a match ID', 'Type a match ID such as smoke-01.');
        matchInput.focus();
        return;
      }
      const found = findMatch(q);
      if (found) renderMatchResult(found);
      else renderMatchNotFound(q);
    });

    $("fill-smoke").addEventListener('click', () => { matchInput.value = 'smoke-01'; matchInput.focus(); });
    $("fill-backup").addEventListener('click', () => { matchInput.value = 'backup-01'; matchInput.focus(); });

    $("verify-button").addEventListener('click', async () => {
      const text = receiptText.value.trim();
      if (!text) {
        verifyResultEl.innerHTML = notice('warn', 'No receipt to verify', 'Paste receipt JSON or choose a file first.');
        receiptText.focus();
        return;
      }
      await verifyText(text);
    });

    $("clear-button").addEventListener('click', () => {
      receiptText.value = '';
      fileNameEl.textContent = 'No file selected';
      verifyResultEl.innerHTML = '';
      $("receipt-file").value = '';
      receiptText.focus();
    });

    $("receipt-file").addEventListener('change', async (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      fileNameEl.textContent = file.name;
      if (file.size > 4 * 1024) {
        verifyResultEl.innerHTML = notice('bad', 'File too large', 'Receipt files are limited to 4 KiB.');
        return;
      }
      const text = await file.text();
      receiptText.value = text;
    });

    document.querySelectorAll('[data-example]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const name = btn.getAttribute('data-example');
        const action = btn.getAttribute('data-action');
        if (action === 'load') await loadExample(name);
        if (action === 'verify') await verifyExample(name);
      });
    });

    window.addEventListener('popstate', () => {
      const epoch = getRoundFromPath();
      loadRound(epoch);
    });

    document.querySelectorAll('[data-round-link]').forEach((a) => {
      a.addEventListener('click', (e) => {
        const epoch = parseInt(a.getAttribute('data-round-link'), 10);
        if (!epoch) return;
        e.preventDefault();
        history.pushState({}, '', '/round/' + epoch);
        loadRound(epoch);
      });
    });
  }

  async function loadConfig() {
    try {
      const { data } = await fetchJson('/api/config');
      config = data;
      $("cfg-chain").textContent = data.chain_id || '';
      $("cfg-producer").textContent = data.producer || '';
      $("cfg-rpc").textContent = data.rpc || '';
    } catch (_) {
      // keep defaults
    }
  }

  document.addEventListener('DOMContentLoaded', async () => {
    wire();
    await loadConfig();
    loadRound(getRoundFromPath());
  });
})();
