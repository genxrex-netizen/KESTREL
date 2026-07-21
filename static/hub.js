function escHtml(s){ return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }

let sock = null;
try {
  sock = io();
  sock.on('connect',    () => { document.getElementById('agw-status').textContent = '● connected'; document.getElementById('agw-status').style.color='#3fb950'; });
  sock.on('disconnect', () => { document.getElementById('agw-status').textContent = '● disconnected'; document.getElementById('agw-status').style.color='#f85149'; });
  sock.on('mesh', pkt => {
    const feed = document.getElementById('mesh-feed');
    const el = document.createElement('div');
    el.className = 'pkt';
    el.innerHTML = `<span class="ts">${pkt.ts}</span><span class="call">${pkt.from}&rarr;${pkt.to}</span> <span class="data">${escHtml(pkt.msg)}</span>${pkt.snr ? ` <span style="color:#8b949e">[SNR ${pkt.snr}]</span>` : ''}`;
    feed.prepend(el);
  });
  sock.on('aprs', pkt => { prependAprsPacket(pkt); updateAprsMapMarker(pkt); });
  sock.on('sms_message', row => addSmsMessage(row));
  sock.on('wx_product', () => { loadWxProducts(); });
  sock.on('fd_qso', () => { if(currentMode==='fieldday') refreshFieldDay(); });
  sock.on('fd_qso_deleted', () => { if(currentMode==='fieldday') refreshFieldDay(); });
  sock.on('emcomm_log', () => { if(currentMode==='emcomm') refreshEmcomm(); });
  sock.on('emcomm_log_deleted', () => { if(currentMode==='emcomm') refreshEmcomm(); });
  sock.on('emcomm_message', () => { if(currentMode==='emcomm') refreshEmcomm(); });
  sock.on('emcomm_message_deleted', () => { if(currentMode==='emcomm') refreshEmcomm(); });
  sock.on('sc_qso', () => { if(currentMode==='space') refreshSpaceQsos(); });
  sock.on('sc_qso_deleted', () => { if(currentMode==='space') refreshSpaceQsos(); });
  sock.on('activity_mode', j => { applyMode(j.mode); });
  sock.on('led', row => addLedFeedEntry(row));
} catch(e) { console.warn('Socket.IO init failed:', e); }

function tab(name, btn){
  document.querySelectorAll('.tab').forEach(t=>t.classList.remove('active'));
  document.querySelectorAll('nav button').forEach(b=>b.classList.remove('active'));
  document.getElementById('tab-'+name).classList.add('active');
  btn.classList.add('active');
  if(name==='status') checkStatus();
  if(name==='mesh') loadNodes();
  if(name==='sms') loadSms();
  if(name==='aprs'){ loadAprsFeed(); loadAprsStations(); loadDirewolfStatus(); }
  if(name==='weather'){ loadWxForecast(); loadWxReadings(); loadWxNarrative(); loadWxProducts(); }
  if(name==='led'){ loadLedProviders(); loadLedSettings(); }
  if(name==='activity'){ loadMode(); loadFdSettings(); loadEmcommIncident(); loadSpaceSettings(); }
  if(name==='books'){
    var ifr = document.getElementById('books-iframe');
    if(ifr && !ifr.src) ifr.src = (location.hostname.endsWith('ko4kks.radio') ? 'https://books.ko4kks.radio/' : 'http://' + location.hostname + ':8083/');
  }
  if(name==='media'){
    var mifr = document.getElementById('media-iframe');
    if(mifr && !mifr.src) mifr.src = (location.hostname.endsWith('ko4kks.radio') ? 'https://media.ko4kks.radio/web/index.html' : 'http://' + location.hostname + ':8096/web/index.html');
  }
}

async function sendMesh(){
  const to  = document.getElementById('mesh-to').value.trim();
  const msg = document.getElementById('mesh-msg').value.trim();
  const res = document.getElementById('mesh-result');
  if(!msg){res.textContent='Enter a message';return;}
  res.textContent='Sending…';
  const r = await fetch('/mesh/send',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({to,msg})});
  const j = await r.json();
  res.textContent = j.ok ? 'Sent ✓' : (j.error||'Error');
  if(j.ok) document.getElementById('mesh-msg').value='';
}

async function loadNodes(){
  const r = await fetch('/mesh/nodes');
  const j = await r.json();
  const el = document.getElementById('mesh-nodes');
  if(!j.nodes.length){el.textContent='No nodes';return;}
  el.innerHTML = j.nodes.map(n =>
    `<div class="pkt"><span class="call">${escHtml(n.name)} (${n.short})</span> <span style="color:#8b949e">${n.id}</span>` +
    (n.snr ? ` SNR:${n.snr}` : '') + (n.bat ? ` Bat:${n.bat}%` : '') +
    (n.lat ? ` ${n.lat.toFixed(4)},${n.lon.toFixed(4)}` : '') + `</div>`
  ).join('');
}

// ── SMS (Phase 10A) ─────────────────────────────────────────────────────────

let smsMessages = [];
let smsPopoutEl = null;
let smsPinnedPhone = null;
let smsPinnedEl = null;

function renderSmsRow(m){
  const isOut = m.direction === 'out';
  const div = document.createElement('div');
  div.className = 'pkt';
  div.innerHTML =
    `<span class="ts">${escHtml(m.ts || '')}</span>` +
    `<span class="${isOut ? 'pkt-tx' : 'pkt-rx'}">${isOut ? 'OUT' : 'IN'}</span> ` +
    `<span class="call">${escHtml(m.phone || '?')}</span> ` +
    `<span class="data">${escHtml(m.body || '')}</span>` +
    (isOut ? ` <span class="mut" style="font-size:11px">[${escHtml(m.status || '')}]</span>` : '');
  return div;
}

function smsThreads(){
  const byPhone = {};
  smsMessages.forEach(m => { (byPhone[m.phone || '?'] = byPhone[m.phone || '?'] || []).push(m); });
  return Object.keys(byPhone).map(phone => {
    const msgs = byPhone[phone].slice().sort((a,b) => (a.ts||'').localeCompare(b.ts||''));
    return { phone, latest: msgs[msgs.length-1], all: msgs, older: msgs.slice(0,-1) };
  }).sort((a,b) => (b.latest.ts||'').localeCompare(a.latest.ts||''));
}

function hideSmsPopout(){
  if(smsPopoutEl){ smsPopoutEl.remove(); smsPopoutEl = null; }
}

function renderSmsBubble(m){
  const isOut = m.direction === 'out';
  const row = document.createElement('div');
  row.className = 'sms-bubble-row ' + (isOut ? 'out' : 'in');
  const bubble = document.createElement('div');
  bubble.className = 'sms-bubble ' + (isOut ? 'out' : 'in');
  bubble.innerHTML =
    `${escHtml(m.body || '')}` +
    `<span class="sms-bubble-meta">${escHtml(m.ts || '')}${isOut ? ' · ' + escHtml(m.status || '') : ''}</span>`;
  row.appendChild(bubble);
  return row;
}

function positionSmsPop(pop, anchor){
  const r = anchor ? anchor.getBoundingClientRect() : {left: 20, top: window.innerHeight - 20, bottom: window.innerHeight - 20, width: 280};
  const popH = pop.getBoundingClientRect().height;
  let top = r.top - popH - 4;
  if(top < 4) top = Math.min(r.bottom + 4, window.innerHeight - popH - 4);
  pop.style.left = Math.max(4, r.left) + 'px';
  pop.style.top = Math.max(4, top) + 'px';
  pop.style.width = Math.max(r.width, 280) + 'px';
}

function findSmsRowEl(phone){
  return document.querySelector(`.sms-thread[data-phone="${CSS.escape(phone)}"]`);
}

function showSmsPopout(anchor, thread){
  hideSmsPopout();
  const pop = document.createElement('div');
  pop.className = 'sms-thread-pop';
  thread.all.forEach(m => pop.appendChild(renderSmsBubble(m)));
  document.body.appendChild(pop);
  positionSmsPop(pop, anchor);
  pop.scrollTop = pop.scrollHeight;
  smsPopoutEl = pop;
}

function closeSmsPinned(){
  if(smsPinnedEl){ smsPinnedEl.remove(); smsPinnedEl = null; }
  smsPinnedPhone = null;
}

function renderSmsPinned(){
  if(!smsPinnedPhone) return;
  const t = smsThreads().find(x => x.phone === smsPinnedPhone);
  if(!t){ closeSmsPinned(); return; }
  if(smsPinnedEl) smsPinnedEl.remove();

  const pop = document.createElement('div');
  pop.className = 'sms-thread-pop sms-thread-pinned';

  const closeBtn = document.createElement('button');
  closeBtn.className = 'sms-pin-close';
  closeBtn.textContent = '×';
  closeBtn.onclick = closeSmsPinned;
  pop.appendChild(closeBtn);

  const scroll = document.createElement('div');
  scroll.className = 'sms-pin-scroll';
  t.all.forEach(m => scroll.appendChild(renderSmsBubble(m)));
  pop.appendChild(scroll);

  const replyRow = document.createElement('div');
  replyRow.className = 'sms-pin-reply';
  const input = document.createElement('input');
  input.placeholder = 'Reply…';
  input.maxLength = 160;
  const sendBtn = document.createElement('button');
  sendBtn.className = 'btn';
  sendBtn.textContent = 'Send';
  const doSend = async () => {
    const body = input.value.trim();
    if(!body) return;
    sendBtn.disabled = true;
    try{
      const r = await fetch('/sms/message',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({phone: t.phone, body})});
      const j = await r.json();
      if(!j.error) input.value = '';
    } finally { sendBtn.disabled = false; }
  };
  sendBtn.onclick = doSend;
  input.addEventListener('keydown', e => { if(e.key === 'Enter') doSend(); });
  replyRow.appendChild(input);
  replyRow.appendChild(sendBtn);
  pop.appendChild(replyRow);

  document.body.appendChild(pop);
  positionSmsPop(pop, findSmsRowEl(t.phone));
  scroll.scrollTop = scroll.scrollHeight;
  smsPinnedEl = pop;
}

function renderSmsThreadRow(t){
  const div = document.createElement('div');
  div.className = 'pkt sms-thread';
  div.dataset.phone = t.phone;
  const m = t.latest, isOut = m.direction === 'out';
  div.innerHTML =
    `<span class="ts">${escHtml(m.ts || '')}</span>` +
    `<span class="${isOut ? 'pkt-tx' : 'pkt-rx'}">${isOut ? 'OUT' : 'IN'}</span> ` +
    `<span class="call">${escHtml(t.phone)}</span> ` +
    `<span class="data">${escHtml(m.body || '')}</span>` +
    (isOut ? ` <span class="mut" style="font-size:11px">[${escHtml(m.status || '')}]</span>` : '') +
    (t.older.length ? ` <span class="badge">+${t.older.length} earlier</span>` : '');
  div.addEventListener('mouseenter', () => { if(smsPinnedPhone !== t.phone) showSmsPopout(div, t); });
  div.addEventListener('mouseleave', () => { if(smsPinnedPhone !== t.phone) hideSmsPopout(); });
  div.addEventListener('click', () => {
    hideSmsPopout();
    if(smsPinnedPhone === t.phone){ closeSmsPinned(); return; }
    smsPinnedPhone = t.phone;
    renderSmsPinned();
  });
  return div;
}

function renderSmsThreads(){
  const feed = document.getElementById('sms-feed');
  if(!feed) return;
  hideSmsPopout();
  if(!smsMessages.length){
    feed.innerHTML = '<div class="mut" style="padding:12px">No messages yet</div>';
    closeSmsPinned();
    return;
  }
  feed.innerHTML = '';
  smsThreads().forEach(t => feed.appendChild(renderSmsThreadRow(t)));
  if(smsPinnedPhone) renderSmsPinned();
}

function addSmsMessage(m){
  if(!document.getElementById('sms-feed')) return;
  smsMessages.push(m);
  renderSmsThreads();
}

async function loadSms(){
  const feed = document.getElementById('sms-feed');
  if(!feed) return;
  feed.innerHTML = '<div class="mut" style="padding:12px">Loading…</div>';
  try{
    const r = await fetch('/sms/message');
    const j = await r.json();
    smsMessages = j.messages || [];
    renderSmsThreads();
  } catch(e){
    feed.innerHTML = '<div class="mut" style="padding:12px">Load failed</div>';
  }
}

async function sendSms(){
  const phone = document.getElementById('sms-phone').value.trim();
  const body  = document.getElementById('sms-body').value.trim();
  const res = document.getElementById('sms-result');
  if(!phone || !body){res.textContent='Enter a phone number and message';return;}
  res.textContent='Sending…';
  const r = await fetch('/sms/message',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({phone,body})});
  const j = await r.json();
  res.textContent = j.error ? j.error : 'Queued ✓';
  if(!j.error) document.getElementById('sms-body').value='';
}

// ── APRS (Live Feed / Compose / By Station) ────────────────────────────────

function aprsParseTs(ts){
  if(!ts) return null;
  let iso = ts.includes('T') ? ts : ts.replace(' ','T');
  if(!/[Zz]|[+-]\d{2}:?\d{2}$/.test(iso)) iso += 'Z';
  const d = new Date(iso);
  return isNaN(d.getTime()) ? null : d;
}
function aprsRelTime(ts){
  const d = aprsParseTs(ts);
  if(!d) return '';
  const diffSec = Math.round((Date.now() - d.getTime())/1000);
  if(diffSec < 5) return 'just now';
  if(diffSec < 60) return diffSec+'s ago';
  const diffMin = Math.round(diffSec/60);
  if(diffMin < 60) return diffMin+'m ago';
  const diffHr = Math.round(diffMin/60);
  if(diffHr < 24) return diffHr+'h ago';
  return Math.round(diffHr/24)+'d ago';
}
function aprsAbsTime(ts){
  const d = aprsParseTs(ts);
  return d ? d.toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'}) : '';
}

function renderAprsPacket(p){
  const div = document.createElement('div');
  div.className = 'pkt pkt-row';
  const isTx = p.direction === 'tx';
  div.innerHTML =
    `<span class="ts">${escHtml(aprsRelTime(p.received_at))}</span>` +
    `<span class="call">${escHtml(p.callsign || '?')}</span> ` +
    `<span class="badge" style="margin-right:6px">${escHtml(p.packet_type || 'unknown')}</span>` +
    `<span class="${isTx ? 'pkt-tx' : 'pkt-rx'}">${isTx ? 'TX' : 'RX'}</span> ` +
    `<span class="data">${escHtml((p.comment || '').slice(0, 80))}</span>`;
  div.onclick = () => {
    const existing = div.querySelector('.pkt-raw');
    if(existing){ existing.remove(); return; }
    let parsed = {};
    try { parsed = JSON.parse(p.raw_parsed || '{}'); } catch(e){}
    const raw = document.createElement('pre');
    raw.className = 'pkt-raw';
    raw.textContent = (p.raw_line || '') + '\n\n' + JSON.stringify(parsed, null, 2);
    div.appendChild(raw);
  };
  return div;
}

function prependAprsPacket(p){
  const feed = document.getElementById('aprs-feed');
  if(!feed) return;
  feed.prepend(renderAprsPacket(p));
  while(feed.children.length > 200) feed.lastChild.remove();
}

async function loadAprsFeed(){
  const feed = document.getElementById('aprs-feed');
  if(!feed) return;
  feed.innerHTML = '<div class="mut" style="padding:12px">Loading…</div>';
  try{
    const r = await fetch('/aprs/packets?limit=200');
    const j = await r.json();
    feed.innerHTML = '';
    (j.packets || []).forEach(p => feed.appendChild(renderAprsPacket(p)));
    if(!j.packets || !j.packets.length) feed.innerHTML = '<div class="mut" style="padding:12px">Waiting for packets…</div>';
  } catch(e){
    feed.innerHTML = '<div class="mut" style="padding:12px">Load failed</div>';
  }
}

async function loadAprsStations(){
  try{
    const r = await fetch('/aprs/stations');
    const j = await r.json();
    const stations = j.stations || [];
    const countEl = document.getElementById('aprs-station-count');
    if(countEl) countEl.textContent = stations.length ? `· ${stations.length}` : '';
    const el = document.getElementById('aprs-stations-list');
    if(el){
      el.innerHTML = stations.length ? stations.map(s => `
        <div style="display:flex;align-items:center;gap:8px;padding:6px 4px;border-bottom:1px solid var(--line);font-size:12px">
          <span class="call" style="min-width:9ch">${escHtml(s.callsign)}</span>
          <span class="mut">${s.packet_count} pkts</span>
          <span style="margin-left:auto;color:var(--mut)">${escHtml(aprsRelTime(s.last_heard))}</span>
        </div>`).join('') : '<div class="mut">No stations yet</div>';
    }
    return stations;
  } catch(e){ return []; }
}

function toggleAprsStations(){
  const el = document.getElementById('aprs-stations-list');
  const arrow = document.getElementById('aprs-stations-toggle');
  const show = el.style.display === 'none';
  el.style.display = show ? 'block' : 'none';
  arrow.textContent = show ? '▲' : '▼';
  if(show) loadAprsStations();
}

function renderAprsStationBreakout(detail){
  const wrap = document.createElement('div');
  const last = detail.recent && detail.recent[0];
  const pathInfo = document.createElement('div');
  pathInfo.className = 'mut';
  pathInfo.style.cssText = 'margin-bottom:10px;font-size:12px';
  pathInfo.textContent = last ? `${detail.callsign} → APRS${last.path ? ' via ' + last.path : ' (direct)'}` : '';
  wrap.appendChild(pathInfo);
  const label = document.createElement('div');
  label.className = 'eyebrow';
  label.style.marginBottom = '4px';
  label.textContent = 'Recent traffic';
  wrap.appendChild(label);
  if(!detail.recent || !detail.recent.length){
    const none = document.createElement('div');
    none.className = 'mut';
    none.textContent = 'No recent traffic';
    wrap.appendChild(none);
  } else {
    detail.recent.slice(0, 10).forEach(p => wrap.appendChild(renderAprsPacket(p)));
  }
  return wrap;
}

async function loadAprsStationCards(){
  const container = document.getElementById('aprs-station-cards');
  if(!container) return;
  container.innerHTML = '<div class="mut">Loading…</div>';
  const stations = await loadAprsStations();
  if(!stations.length){ container.innerHTML = '<div class="mut">No stations heard in last 24h</div>'; return; }
  container.innerHTML = '';
  stations.forEach(s => {
    const card = document.createElement('div');
    card.className = 'station-card';
    const head = document.createElement('div');
    head.className = 'station-card-head';
    head.innerHTML =
      `<span class="call" style="min-width:10ch;font-size:15px">${escHtml(s.callsign)}</span>` +
      `<span class="badge">${escHtml(s.packet_type || 'unknown')}</span>` +
      `<span class="mut">${s.packet_count} pkts</span>` +
      `<span style="margin-left:auto">${escHtml(aprsRelTime(s.last_heard))}</span>` +
      `<span class="mut" style="font-size:11px">${escHtml(aprsAbsTime(s.last_heard))}</span>` +
      `<span class="mut aprs-card-arrow">▼</span>`;
    const body = document.createElement('div');
    body.className = 'station-card-body';
    body.style.display = 'none';
    head.onclick = async () => {
      const show = body.style.display === 'none';
      body.style.display = show ? 'block' : 'none';
      head.querySelector('.aprs-card-arrow').textContent = show ? '▲' : '▼';
      if(show && !body.dataset.loaded){
        body.innerHTML = '<div class="mut">Loading…</div>';
        try{
          const r = await fetch(`/aprs/stations/${encodeURIComponent(s.callsign)}`);
          const detail = await r.json();
          body.innerHTML = '';
          body.appendChild(renderAprsStationBreakout(detail));
          body.dataset.loaded = '1';
        } catch(e){ body.innerHTML = '<div class="mut">Load failed</div>'; }
      }
    };
    card.appendChild(head);
    card.appendChild(body);
    container.appendChild(card);
  });
}

function setAprsView(view, btn){
  document.querySelectorAll('.aprs-view-btn').forEach(b => {
    const active = b === btn;
    b.classList.toggle('active', active);
    b.style.background = active ? 'var(--acc)' : 'var(--chip)';
    b.style.color = active ? 'var(--btn-fg)' : 'var(--mut)';
  });
  document.getElementById('aprs-view-live').style.display = view === 'live' ? 'grid' : 'none';
  document.getElementById('aprs-view-stations').style.display = view === 'stations' ? 'block' : 'none';
  document.getElementById('aprs-view-map').style.display = view === 'map' ? 'block' : 'none';
  if(view === 'stations') loadAprsStationCards();
  if(view === 'map'){ initAprsMap(); loadAprsPositions(); }
}

// ── APRS offline station map (Leaflet + local PMTiles basemap) ─────────────
let aprsMap = null;
let aprsMapMarkers = {};  // callsign -> L.CircleMarker

function initAprsMap(){
  if(aprsMap) { setTimeout(() => aprsMap.invalidateSize(), 0); return; }
  aprsMap = L.map('aprs-map', { attributionControl: true }).setView([29.05, -81.15], 10);
  const tiles = protomapsL.leafletLayer({
    url: '/data/maps/volusia.pmtiles',
    flavor: 'dark',
    maxDataZoom: 15,
    attribution: '&copy; <a href="https://openstreetmap.org/copyright">OpenStreetMap</a> contributors, offline extract via Protomaps',
  });
  tiles.addTo(aprsMap);
  setTimeout(() => aprsMap.invalidateSize(), 0);
}

function aprsMarkerPopup(p){
  return `<b>${escHtml(p.callsign)}</b> <span class="mut">(${escHtml(p.packet_type || 'position')})</span><br>` +
         `${escHtml(p.comment || '')}<br>` +
         `<span class="mut">${escHtml(aprsAbsTime(p.received_at))}</span>`;
}

function upsertAprsMarker(p){
  if(p.lat == null || p.lon == null) return;
  const existing = aprsMapMarkers[p.callsign];
  if(existing){
    existing.setLatLng([p.lat, p.lon]);
    existing.setPopupContent(aprsMarkerPopup(p));
  } else {
    const m = L.circleMarker([p.lat, p.lon], {
      radius: 7, weight: 2, color: '#f2a33c', fillColor: '#f2a33c', fillOpacity: 0.5,
    }).bindPopup(aprsMarkerPopup(p));
    m.addTo(aprsMap);
    aprsMapMarkers[p.callsign] = m;
  }
}

async function loadAprsPositions(){
  if(!aprsMap) return;
  try{
    const r = await fetch('/aprs/positions?hours=24');
    const j = await r.json();
    (j.positions || []).forEach(upsertAprsMarker);
  } catch(e){ console.warn('loadAprsPositions failed', e); }
}

function updateAprsMapMarker(pkt){
  if(!aprsMap || pkt.lat == null || pkt.lon == null) return;
  upsertAprsMarker(pkt);
}

// ── Digipeater controls (Phase 8) ───────────────────────────────────────────
function renderDirewolfStatus(s){
  const badge = document.getElementById('digi-status-badge');
  const toggle = document.getElementById('digi-toggle');
  const applyBox = document.getElementById('digi-apply-box');
  toggle.checked = s.staged_pending ? !!s.staged_digipeat_enabled : s.live_digipeat_active;
  if(s.live_digipeat_active){
    badge.textContent = 'ACTIVE';
    badge.style.color = 'var(--ok)';
  } else {
    badge.textContent = 'OFF';
    badge.style.color = 'var(--mut)';
  }
  if(s.staged_pending){
    applyBox.style.display = 'block';
    document.getElementById('digi-apply-cmd').textContent =
      'sudo cp ' + s.staged_path + ' /etc/direwolf.conf && sudo systemctl restart direwolf';
  } else {
    applyBox.style.display = 'none';
  }
}

async function loadDirewolfStatus(){
  try{
    const r = await fetch('/direwolf/status');
    renderDirewolfStatus(await r.json());
  } catch(e){ console.warn('loadDirewolfStatus failed', e); }
}

async function toggleDigipeat(){
  const enabled = document.getElementById('digi-toggle').checked;
  try{
    const r = await fetch('/direwolf/digipeat', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({enabled}),
    });
    const j = await r.json();
    renderDirewolfStatus(j);
  } catch(e){ console.warn('toggleDigipeat failed', e); }
}

function updateAprsComposeFields(){
  const type = document.getElementById('aprs-msgtype').value;
  document.getElementById('aprs-field-tocall').style.display = type === 'direct' ? 'block' : 'none';
  document.getElementById('aprs-field-bulletin').style.display = type === 'broadcast' ? 'block' : 'none';
  document.getElementById('aprs-field-position').style.display = type === 'position' ? 'block' : 'none';
  document.getElementById('aprs-field-path').style.display = type === 'position' ? 'none' : 'block';
  document.getElementById('aprs-msg-label').textContent = type === 'position' ? 'Comment (optional)' : 'Message';
}

function setAprsPosMode(mode){
  document.getElementById('aprs-pos-address').style.display = mode === 'address' ? 'block' : 'none';
  document.getElementById('aprs-pos-coords').style.display = mode === 'coords' ? 'block' : 'none';
  const addrBtn = document.getElementById('aprs-pos-mode-addr');
  const coordBtn = document.getElementById('aprs-pos-mode-coord');
  addrBtn.style.background = mode === 'address' ? 'var(--acc)' : 'var(--chip)';
  addrBtn.style.color = mode === 'address' ? 'var(--btn-fg)' : 'var(--mut)';
  coordBtn.style.background = mode === 'coords' ? 'var(--acc)' : 'var(--chip)';
  coordBtn.style.color = mode === 'coords' ? 'var(--btn-fg)' : 'var(--mut)';
}

let aprsGeocodeResult = null;

async function geocodeAprsAddress(){
  const addr = document.getElementById('aprs-address').value.trim();
  const out = document.getElementById('aprs-geocode-result');
  aprsGeocodeResult = null;
  if(addr.length < 3){ out.textContent = 'Enter an address'; return; }
  out.textContent = 'Locating…';
  try{
    const r = await fetch('/aprs/geocode?q=' + encodeURIComponent(addr));
    const j = await r.json();
    if(!r.ok) throw new Error(j.error || 'Geocode failed');
    aprsGeocodeResult = j;
    out.innerHTML = `<span style="color:var(--ok)">✓ ${j.lat.toFixed(5)}, ${j.lon.toFixed(5)}</span><br>${escHtml(j.display_name)}`;
  } catch(e){
    out.innerHTML = `<span style="color:var(--err)">${escHtml(e.message)}</span>`;
  }
}

function updateAprsCharCount(){
  const len = document.getElementById('aprs-msg').value.length;
  document.getElementById('aprs-char-count').textContent = len + '/67';
}

async function sendAprs(){
  const type = document.getElementById('aprs-msgtype').value;
  const res = document.getElementById('aprs-result');
  const msg = document.getElementById('aprs-msg').value.trim();

  if(type === 'position'){
    const usingAddress = document.getElementById('aprs-pos-address').style.display !== 'none';
    let lat, lon;
    if(usingAddress){
      if(!aprsGeocodeResult){ res.textContent = 'Locate an address first'; return; }
      lat = aprsGeocodeResult.lat; lon = aprsGeocodeResult.lon;
    } else {
      lat = parseFloat(document.getElementById('aprs-lat').value);
      lon = parseFloat(document.getElementById('aprs-lon').value);
      if(isNaN(lat) || isNaN(lon)){ res.textContent = 'Enter valid coordinates'; return; }
    }
    res.textContent = 'Sending…';
    try{
      const r = await fetch('/aprs/send_position', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({lat, lon, comment: msg})});
      const j = await r.json();
      res.textContent = j.ok ? `Beacon sent — ${j.aprs_lat}/${j.aprs_lon}` : (j.error || 'Error');
      if(j.ok){ document.getElementById('aprs-msg').value = ''; updateAprsCharCount(); }
    } catch(e){ res.textContent = 'Send failed'; }
    return;
  }

  if(!msg){ res.textContent = 'Enter a message'; return; }
  const path = document.getElementById('aprs-path').value;
  const to = type === 'broadcast'
    ? document.getElementById('aprs-bulletin-slot').value
    : document.getElementById('aprs-to').value.trim().toUpperCase();
  if(!to){ res.textContent = 'Enter a callsign'; return; }

  res.textContent = 'Sending…';
  try{
    const r = await fetch('/send', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({to, msg, path})});
    const j = await r.json();
    res.textContent = j.ok ? 'Sent ✓' : (j.error || 'Error');
    if(j.ok){ document.getElementById('aprs-msg').value=''; updateAprsCharCount(); }
  } catch(e){ res.textContent = 'Send failed'; }
}

function _wxNum(id){
  const v = document.getElementById(id).value.trim();
  return v === '' ? null : Number(v);
}

async function sendWx(){
  const res = document.getElementById('wx-result');
  const infoEl = document.getElementById('wx-info');
  const body = {
    wind_dir: _wxNum('wx-dir'), wind_speed: _wxNum('wx-speed'), gust: _wxNum('wx-gust'),
    temp_f: _wxNum('wx-temp'), rain_1h: _wxNum('wx-rain1h'), rain_24h: _wxNum('wx-rain24h'),
    rain_midnight: _wxNum('wx-rainmid'), humidity: _wxNum('wx-humidity'),
    pressure_mb: _wxNum('wx-pressure'), comment: document.getElementById('wx-comment').value.trim(),
  };
  res.textContent='Sending…';
  const r = await fetch('/wx/send',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const j = await r.json();
  res.textContent = j.ok ? 'Sent ✓' : (j.error||'Error');
  infoEl.textContent = j.info || '';
  if(j.ok){ loadWxForecast(); loadWxReadings(); loadWxNarrative(); loadWxChips(); }
}

async function loadWxForecast(){
  const el = document.getElementById('wx-forecast');
  const r = await fetch('/wx/forecast');
  const j = await r.json();
  if(!j.available){ el.textContent = j.reason; return; }
  const sign = j.trend_delta_3h_mb > 0 ? '+' : '';
  el.innerHTML = `<b>${escHtml(j.zambretti_text)}</b> (code ${j.zambretti_code}) — ${j.pressure_mb} mb, ${escHtml(j.trend)} (${sign}${j.trend_delta_3h_mb} mb/3h)` +
                 `<div style="color:#8b949e;font-size:11px;margin-top:4px">as of ${j.as_of.slice(0,16).replace('T',' ')} UTC</div>`;
}

async function loadWxNarrative(){
  const el = document.getElementById('wx-narrative');
  el.textContent = 'Thinking… (can take a couple minutes on this hardware)';
  const r = await fetch('/wx/narrative');
  const j = await r.json();
  el.textContent = j.available ? j.narrative : (j.reason || 'Narrative unavailable.');
}

function setWxView(view, btn){
  document.querySelectorAll('.wx-view-btn').forEach(b => {
    const active = b === btn;
    b.classList.toggle('active', active);
    b.style.background = active ? 'var(--acc)' : 'var(--chip)';
    b.style.color = active ? 'var(--btn-fg)' : 'var(--mut)';
  });
  document.getElementById('wx-view-dashboard').style.display = view === 'dashboard' ? 'block' : 'none';
  document.getElementById('wx-view-admin').style.display = view === 'admin' ? 'block' : 'none';
}

function _wxReadingLine(rd){
  const parts = [];
  if(rd.temp_f != null) parts.push(`${rd.temp_f}°F`);
  if(rd.pressure_mb != null) parts.push(`${rd.pressure_mb}mb`);
  if(rd.humidity != null) parts.push(`${rd.humidity}%RH`);
  if(rd.wind_speed != null) parts.push(`${rd.wind_speed}mph@${rd.wind_dir ?? '?'}°`);
  if(rd.lightning_strikes != null) parts.push(`⚡${rd.lightning_strikes}${rd.lightning_dist_km != null ? ` @${rd.lightning_dist_km}km` : ''}`);
  return parts.join(' ') || '(no fields)';
}

function _wxSourceTag(rd){
  if(rd.source === 'aprs') return ` <span class="call">[${escHtml(rd.source_id||'?')}]</span>`;
  if(rd.source === 'arduino') return ` <span class="call">[nano]</span>`;
  if(rd.source === 'metar') return ` <span class="call">[METAR ${escHtml(rd.source_id||'?')}]</span>`;
  return '';
}

async function loadWxReadings(){
  const el = document.getElementById('wx-readings');
  const cur = document.getElementById('wx-current');
  const r = await fetch('/wx/history?hours=72');
  const j = await r.json();
  if(!j.readings.length){
    el.textContent = 'No readings logged yet — transmit a WX beacon or pull a METAR from the Admin tab to start building history.';
    cur.textContent = 'No readings yet.';
    return;
  }
  const latest = j.readings[0];
  cur.innerHTML = `<b>${_wxReadingLine(latest)}</b>${_wxSourceTag(latest)}` +
                   `<div style="color:var(--mut);font-size:11px;margin-top:2px">as of ${latest.ts.slice(0,16).replace('T',' ')} UTC</div>`;
  el.innerHTML = j.readings.map(rd =>
    `<div class="pkt"><span class="ts">${rd.ts.slice(0,16).replace('T',' ')}</span> ${_wxReadingLine(rd)}${_wxSourceTag(rd)}</div>`
  ).join('');
}

function _wxChip(label, ok){
  return `<span class="chip" style="opacity:${ok?1:0.4}">${escHtml(label)}</span>`;
}

async function loadWxChips(){
  const el = document.getElementById('wx-chips');
  const [fcRes, histRes] = await Promise.all([fetch('/wx/forecast'), fetch('/wx/history?hours=72')]);
  const fc = await fcRes.json();
  const hist = await histRes.json();
  const hasLightning = hist.readings.some(r => r.lightning_strikes != null);
  const hasMetar = hist.readings.some(r => r.source === 'metar');
  el.innerHTML = [
    _wxChip('ZAMBRETTI', !!fc.available),
    _wxChip('TENDENCY', !!fc.available),
    _wxChip('CLIMATOLOGY', true),
    _wxChip('LIGHTNING', hasLightning),
    _wxChip('METAR', hasMetar),
  ].join('');
}

function _wxMetarLine(p){
  const pd = p.parsed || {};
  const parts = [];
  if(pd.temp_c != null) parts.push(`${pd.temp_c}°C/${pd.dewpoint_c}°C dp`);
  if(pd.wind_speed_kt != null) parts.push(`wind ${pd.wind_dir_deg ?? 'VRB'}@${pd.wind_speed_kt}kt${pd.gust_kt ? `G${pd.gust_kt}` : ''}`);
  if(pd.altimeter_inhg != null) parts.push(`alt ${pd.altimeter_inhg.toFixed(2)}"`);
  if(pd.pressure_mb != null) parts.push(`${pd.pressure_mb}mb`);
  return parts.join(' · ') || '(no fields parsed)';
}

async function loadWxProducts(){
  const metarEl = document.getElementById('wx-metar');
  const tafEl = document.getElementById('wx-taf');
  const r = await fetch('/wx/sms/products?limit=20');
  const j = await r.json();
  const metar = j.products.find(p => p.kind === 'metar');
  const taf = j.products.find(p => p.kind === 'taf');
  metarEl.innerHTML = metar
    ? `<b>${escHtml(metar.station)}</b> ${_wxMetarLine(metar)}<div style="color:var(--mut);font-size:11px;margin-top:2px">${escHtml(metar.raw_text)}<br>received ${metar.ts.slice(0,16).replace('T',' ')} UTC</div>`
    : 'No METAR pulled yet — use Admin tab.';
  tafEl.innerHTML = taf
    ? `<b>${escHtml(taf.station)}</b><div style="color:var(--mut);font-size:11px;margin-top:2px">${escHtml(taf.raw_text)}<br>received ${taf.ts.slice(0,16).replace('T',' ')} UTC</div>`
    : 'No TAF pulled yet — use Admin tab.';
  loadWxChips();
}

async function pullWxSms(kind){
  const res = document.getElementById('wx-sms-result');
  const station = document.getElementById('wx-sms-station').value.trim().toUpperCase() || 'KDAB';
  res.textContent = 'Sending…';
  try {
    const r = await fetch('/wx/sms/pull', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({kind, station})});
    const j = await r.json();
    res.textContent = r.ok ? 'Request sent ✓ (reply arrives via SMS, check Dashboard)' : (j.error || 'Error');
  } catch(e) { res.textContent = 'Send failed'; }
}

// ── LED matrix control (Phase 6 Wave 2) ─────────────────────────────────────

let ledFeedEntries = [];

function addLedFeedEntry(row){
  ledFeedEntries.unshift(row);
  ledFeedEntries = ledFeedEntries.slice(0, 30);
  const el = document.getElementById('led-feed');
  if(!el) return;
  el.innerHTML = ledFeedEntries.map(r =>
    `<div class="pkt"><span class="ts">${r.ts}</span> <span class="call">[${escHtml(r.key)}]</span> ${escHtml(r.text)}</div>`
  ).join('');
}

async function sendLed(){
  const res = document.getElementById('led-send-result');
  const text = document.getElementById('led-text').value.trim();
  const line = document.getElementById('led-line').value;
  if(!text){ res.textContent = 'Enter text'; return; }
  res.textContent = 'Sending…';
  const r = await fetch('/led/send', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({text, line})});
  const j = await r.json();
  res.textContent = j.ok ? 'Sent ✓' : (j.error || 'Error');
}

async function loadLedProviders(){
  const el = document.getElementById('led-providers');
  const [provRes, setRes] = await Promise.all([fetch('/led/providers'), fetch('/led/settings')]);
  const provs = (await provRes.json()).providers;
  const settings = await setRes.json();
  el.innerHTML = provs.map(p =>
    `<label style="display:flex;align-items:center;gap:6px;font-weight:normal">` +
    `<input type="checkbox" class="led-provider-cb" value="${p.key}" ${settings.enabled.includes(p.key) ? 'checked' : ''}> ${escHtml(p.label)}</label>`
  ).join('');
}

async function loadLedSettings(){
  const r = await fetch('/led/settings');
  const j = await r.json();
  document.getElementById('led-interval').value = j.interval_s;
  document.getElementById('led-brightness').value = j.brightness;
  document.getElementById('led-brightness-val').textContent = j.brightness + '%';
  _setLedToggleBtn(j.running);
}

async function setLedBrightness(percent){
  const res = document.getElementById('led-brightness-result');
  res.textContent = 'Sending…';
  const r = await fetch('/led/brightness', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({percent: parseInt(percent, 10)})});
  const j = await r.json();
  res.textContent = j.ok ? 'Sent ✓' : (j.error || 'Error');
}

function _setLedToggleBtn(running){
  const btn = document.getElementById('led-toggle-btn');
  btn.textContent = running ? 'Stop rotation' : 'Start rotation';
  btn.dataset.running = running ? '1' : '0';
}

async function saveLedSettings(){
  const res = document.getElementById('led-settings-result');
  const enabled = [...document.querySelectorAll('.led-provider-cb:checked')].map(cb => cb.value);
  const interval_s = parseInt(document.getElementById('led-interval').value, 10) || 20;
  res.textContent = 'Saving…';
  const r = await fetch('/led/settings', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({enabled, interval_s})});
  const j = await r.json();
  document.getElementById('led-interval').value = j.interval_s;
  res.textContent = 'Saved ✓';
}

async function toggleLedRotation(){
  const btn = document.getElementById('led-toggle-btn');
  const running = btn.dataset.running !== '1';
  const r = await fetch('/led/settings', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({running})});
  const j = await r.json();
  _setLedToggleBtn(j.running);
}

async function askLlm(){
  const prompt = document.getElementById('llm-prompt').value.trim();
  const out    = document.getElementById('llm-out');
  const status = document.getElementById('llm-status');
  const srcEl  = document.getElementById('llm-sources');
  if(!prompt) return;
  status.textContent='Thinking… (can take a minute or more, this is a local offline model)'; out.textContent=''; srcEl.innerHTML='';
  const r = await fetch('/llm',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({prompt})});
  const j = await r.json();
  status.textContent = r.ok ? '' : (j.error || 'Error');
  out.textContent = j.choices?.[0]?.message?.content ?? (r.ok ? JSON.stringify(j,null,2) : '');
  const seen = new Set();
  const uniqSources = (j.sources || []).filter(s => {
    const key = s.kind + ':' + (s.id ?? s.path);
    if (seen.has(key)) return false;
    seen.add(key); return true;
  });
  srcEl.innerHTML = uniqSources.length
    ? 'Sources: ' + uniqSources.map(s => {
        const href = s.kind === 'kiwix' ? s.path : `/librarian/open/${s.id}`;
        return `<a class="chip" href="${href}" target="_blank" rel="noopener">${escHtml(s.label)}</a>`;
      }).join('')
    : '';
}

async function lookupCall(){
  const call = document.getElementById('cs-input').value.trim();
  const out  = document.getElementById('cs-out');
  if(!call) return;
  out.textContent='Looking up…';
  const r = await fetch('/callsign/'+encodeURIComponent(call));
  const j = await r.json();
  const h = j.hamdb?.callsign;
  if(h){
    out.textContent = [
      'Call:    '+h.call,
      'Name:    '+[h.fname,h.mi,h.name].filter(Boolean).join(' '),
      'Class:   '+h.class,
      'Grid:    '+h.grid,
      'QTH:     '+h.addr2+', '+h.state,
      'Expires: '+h.expires,
    ].join('\n');
  } else {
    out.textContent = JSON.stringify(j, null, 2);
  }
}

async function checkStatus(){
  const svcs = [
    ['s-direwolf',  '/status/direwolf'],
    ['s-aprsack',   '/status/aprs-ack'],
    ['s-ollama',    '/status/hailo-ollama'],
    ['s-openwebui', '/status/openwebui'],
    ['s-kiwix',     '/status/kiwix'],
    ['s-calibre',   '/status/calibre'],
    ['s-jellyfin',  '/status/jellyfin'],
    ['s-nginx',     '/status/nginx'],
  ];
  for(const [id, url] of svcs){
    fetch(url).then(r=>r.json()).then(j=>{
      const el = document.getElementById(id);
      el.innerHTML = '<span class="dot '+(j.active?'ok':'err')+'"></span>'+(j.active?'active':'inactive');
    }).catch(()=>{
      document.getElementById(id).innerHTML='<span class="dot err"></span>error';
    });
  }
}

let currentMode = 'none';

function applyMode(mode){
  currentMode = mode;
  document.querySelectorAll('.mode-btn').forEach(b=>b.classList.toggle('active', b.dataset.mode===mode));
  const fdPanel = document.getElementById('fd-panel');
  if(fdPanel){
    fdPanel.style.display = mode==='fieldday' ? 'block' : 'none';
    if(mode==='fieldday') refreshFieldDay();
  }
  const ecPanel = document.getElementById('emcomm-panel');
  if(ecPanel){
    ecPanel.style.display = mode==='emcomm' ? 'block' : 'none';
    if(mode==='emcomm') refreshEmcomm();
  }
  const spPanel = document.getElementById('space-panel');
  if(spPanel){
    spPanel.style.display = mode==='space' ? 'block' : 'none';
    if(mode==='space') refreshSpace();
  }
}

async function loadMode(){
  const r = await fetch('/activity/mode');
  const j = await r.json();
  applyMode(j.mode);
}

async function setMode(mode){
  await fetch('/admin/activity/mode',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode})});
  applyMode(mode);
}

async function loadFdSettings(){
  const r = await fetch('/fd/settings');
  const j = await r.json();
  document.getElementById('fd-station-call').value = j.station_call || '';
  document.getElementById('fd-station-class').value = j.station_class || '';
  document.getElementById('fd-station-section').value = j.station_section || '';
}

async function saveFdSettings(){
  const station_call = document.getElementById('fd-station-call').value;
  const station_class = document.getElementById('fd-station-class').value;
  const station_section = document.getElementById('fd-station-section').value;
  await fetch('/fd/settings',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({station_call,station_class,station_section})});
}

async function logFdQso(){
  const callsign = document.getElementById('fd-qso-call').value.trim();
  const band = document.getElementById('fd-qso-band').value;
  const mode = document.getElementById('fd-qso-mode').value;
  const their_class = document.getElementById('fd-qso-class').value.trim();
  const their_section = document.getElementById('fd-qso-section').value.trim();
  const res = document.getElementById('fd-qso-result');
  if(!callsign){res.textContent='Enter a callsign';return;}
  const r = await fetch('/fd/qso',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({callsign,band,mode,their_class,their_section})});
  const j = await r.json();
  if(j.error){res.textContent=j.error;return;}
  res.textContent = j.is_dupe ? 'Logged (DUPE, 0 pts)' : `Logged ✓ (+${j.points} pts)`;
  document.getElementById('fd-qso-call').value='';
  document.getElementById('fd-qso-class').value='';
  document.getElementById('fd-qso-section').value='';
  refreshFieldDay();
}

async function deleteFdQso(id){
  await fetch('/fd/qso/'+id,{method:'DELETE'});
  refreshFieldDay();
}

function renderFdTable(qsos){
  const table = document.getElementById('fd-table');
  table.innerHTML = '<tr><th>Time</th><th>Call</th><th>Band</th><th>Mode</th><th>Class</th><th>Sect</th><th>Pts</th><th></th></tr>' +
    qsos.map(q => `<tr class="${q.is_dupe?'dupe':''}">
      <td>${q.ts.split('T')[1].split('.')[0]}</td><td>${escHtml(q.callsign)}</td><td>${q.band}</td><td>${q.mode}</td>
      <td>${escHtml(q.their_class||'')}</td><td>${escHtml(q.their_section||'')}</td><td>${q.points}</td>
      <td><button class="btn" style="background:#21262d;font-size:11px;padding:2px 6px;margin:0" onclick="deleteFdQso(${q.id})">x</button></td>
    </tr>`).join('');
}

async function refreshFieldDay(){
  const r = await fetch('/fd/qso');
  const j = await r.json();
  renderFdTable(j.qsos);
  const s = await (await fetch('/fd/summary')).json();
  document.getElementById('fd-summary-line').textContent = `${s.total_qsos} QSOs (${s.dupes} dupes) · ${s.total_points} points`;
}

async function loadEmcommIncident(){
  const r = await fetch('/emcomm/incident');
  const j = await r.json();
  document.getElementById('ec-incident-name').value = j.incident_name || '';
  document.getElementById('ec-op-period').value = j.op_period || '';
  document.getElementById('ec-position').value = j.position || '';
  document.getElementById('ec-tactical-call').value = j.tactical_callsign || '';
}

async function saveEmcommIncident(){
  const incident_name = document.getElementById('ec-incident-name').value;
  const op_period = document.getElementById('ec-op-period').value;
  const position = document.getElementById('ec-position').value;
  const tactical_callsign = document.getElementById('ec-tactical-call').value;
  await fetch('/emcomm/incident',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({incident_name,op_period,position,tactical_callsign})});
}

async function logEmcommEntry(){
  const entry = document.getElementById('ec-log-entry').value.trim();
  if(!entry) return;
  await fetch('/emcomm/log',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({entry})});
  document.getElementById('ec-log-entry').value='';
  refreshEmcomm();
}

async function deleteEmcommEntry(id){
  await fetch('/emcomm/log/'+id,{method:'DELETE'});
  refreshEmcomm();
}

async function snapEmcommPhoto(){
  const res = document.getElementById('ec-capture-result');
  res.textContent = 'Capturing...';
  const r = await fetch('/emcomm/photo',{method:'POST'});
  const j = await r.json();
  res.textContent = j.error ? j.error : '';
  refreshEmcomm();
}

async function recordEmcommAudio(){
  const res = document.getElementById('ec-capture-result');
  res.textContent = 'Recording (10s)...';
  const r = await fetch('/emcomm/audio',{method:'POST'});
  const j = await r.json();
  res.textContent = j.error ? j.error : '';
  refreshEmcomm();
}

async function sendEmcommMessage(){
  const msg_to = document.getElementById('ec-msg-to').value.trim();
  const msg_from = document.getElementById('ec-msg-from').value.trim();
  const subject = document.getElementById('ec-msg-subject').value.trim();
  const body = document.getElementById('ec-msg-body').value.trim();
  const res = document.getElementById('ec-msg-result');
  if(!msg_to || !msg_from || !body){res.textContent='Fill in to, from, and message';return;}
  const r = await fetch('/emcomm/message',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({msg_to,msg_from,subject,body})});
  const j = await r.json();
  if(j.error){res.textContent=j.error;return;}
  res.textContent = 'Sent ✓';
  document.getElementById('ec-msg-subject').value='';
  document.getElementById('ec-msg-body').value='';
  refreshEmcomm();
}

async function setEmcommMessageStatus(id, status){
  await fetch('/emcomm/message/'+id+'/status',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({status})});
  refreshEmcomm();
}

async function deleteEmcommMessage(id){
  await fetch('/emcomm/message/'+id,{method:'DELETE'});
  refreshEmcomm();
}

function renderEmcommLogTable(log){
  const table = document.getElementById('ec-log-table');
  table.innerHTML = '<tr><th>Time</th><th>Entry</th><th>By</th><th></th></tr>' +
    log.map(e => {
      let media = '';
      if(e.photo_path) media = `<br><a href="/emcomm/photo/${e.id}" target="_blank"><img src="/emcomm/photo/${e.id}" style="max-width:120px;max-height:90px;margin-top:4px;border-radius:4px"></a>`;
      if(e.audio_path) media = `<br><audio controls src="/emcomm/audio/${e.id}" style="height:28px;margin-top:4px"></audio>`;
      return `<tr>
        <td>${e.ts.split('T')[1].split('.')[0]}</td><td>${escHtml(e.entry)}${media}</td><td>${escHtml(e.logged_by)}</td>
        <td><button class="btn status-btn" onclick="deleteEmcommEntry(${e.id})">x</button></td>
      </tr>`;
    }).join('');
}

function renderEmcommMsgTable(msgs){
  const table = document.getElementById('ec-msg-table');
  table.innerHTML = '<tr><th>Time</th><th>To</th><th>From</th><th>Subject</th><th>Status</th><th></th></tr>' +
    msgs.map(m => `<tr>
      <td>${m.ts.split('T')[1].split('.')[0]}</td><td>${escHtml(m.msg_to)}</td><td>${escHtml(m.msg_from)}</td><td>${escHtml(m.subject)}</td>
      <td><span class="status-badge ${m.status}">${m.status}</span></td>
      <td>
        <button class="btn status-btn" onclick="setEmcommMessageStatus(${m.id},'sent')">Sent</button>
        <button class="btn status-btn" onclick="setEmcommMessageStatus(${m.id},'received')">Recv</button>
        <button class="btn status-btn" onclick="setEmcommMessageStatus(${m.id},'delivered')">Deliv</button>
        <button class="btn status-btn" onclick="deleteEmcommMessage(${m.id})">x</button>
      </td>
    </tr>`).join('');
}

async function refreshEmcomm(){
  const log = await (await fetch('/emcomm/log')).json();
  renderEmcommLogTable(log.log);
  const msgs = await (await fetch('/emcomm/message')).json();
  renderEmcommMsgTable(msgs.messages);
  const s = await (await fetch('/emcomm/summary')).json();
  document.getElementById('ec-summary-line').textContent = `${s.log_count} entries · ${s.message_count} messages`;
}

function fmtUtc(iso){
  if(!iso) return '—';
  const d = new Date(iso);
  const pad = n => String(n).padStart(2,'0');
  return `${pad(d.getUTCMonth()+1)}/${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}Z`;
}

async function loadSpaceSettings(){
  const r = await fetch('/space/settings');
  const j = await r.json();
  document.getElementById('sp-station-call').value = j.station_call || '';
  document.getElementById('sp-station-grid').value = j.station_grid || '';
}

async function saveSpaceSettings(){
  const station_call = document.getElementById('sp-station-call').value;
  const station_grid = document.getElementById('sp-station-grid').value;
  await fetch('/space/settings',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({station_call,station_grid})});
}

async function refreshTle(){
  const status = document.getElementById('sp-tle-status');
  status.textContent = 'Fetching…';
  const r = await fetch('/space/tle/refresh',{method:'POST'});
  const j = await r.json();
  status.textContent = j.ok ? 'Updated ✓' : 'Fetch failed (offline?)';
  refreshSpacePasses();
}

async function refreshSpacePasses(){
  const status = document.getElementById('sp-tle-status');
  const tle = await (await fetch('/space/tle')).json();
  if(tle.fetched_at){
    status.textContent = (tle.stale ? '⚠ stale — ' : '') + 'TLE: ' + fmtUtc(tle.fetched_at);
  } else {
    status.textContent = '⚠ no TLE data yet';
  }
  const r = await fetch('/space/passes');
  const j = await r.json();
  const table = document.getElementById('sp-pass-table');
  table.innerHTML = '<tr><th>Sat</th><th>AOS</th><th>TCA (max el)</th><th>LOS</th><th>Dur</th></tr>' +
    j.passes.map(p => `<tr title="${escHtml(p.notes||'')}">
      <td>${escHtml(p.satellite)}</td><td>${fmtUtc(p.aos)}</td>
      <td>${fmtUtc(p.tca)} (${p.max_el!==undefined?p.max_el+'°':'?'})</td>
      <td>${fmtUtc(p.los)}</td><td>${p.duration_min!==undefined?p.duration_min+'m':'?'}</td>
    </tr>`).join('');
}

async function refreshSpaceMoon(){
  const r = await fetch('/space/moon');
  const j = await r.json();
  const now = j.now;
  document.getElementById('sp-moon-now').textContent =
    now.up ? `Moon up: Az ${now.az}° El ${now.el}° · ${Math.round(now.range_km).toLocaleString()} km` : `Moon down (Az ${now.az}° El ${now.el}°)`;
  document.getElementById('sp-moon-windows').innerHTML = j.windows.length ?
    j.windows.map(w => `${fmtUtc(w.start)} → ${fmtUtc(w.end)}${w.ongoing?' (in progress)':''}`).join('<br>') :
    'No windows in range';
}

async function logSpaceQso(){
  const satellite = document.getElementById('sp-qso-sat').value;
  const callsign = document.getElementById('sp-qso-call').value.trim();
  const mode = document.getElementById('sp-qso-mode').value;
  const their_grid = document.getElementById('sp-qso-grid').value.trim();
  const notes = document.getElementById('sp-qso-notes').value.trim();
  const res = document.getElementById('sp-qso-result');
  if(!callsign){res.textContent='Enter a callsign';return;}
  const r = await fetch('/space/qso',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({satellite,callsign,mode,their_grid,notes})});
  const j = await r.json();
  if(j.error){res.textContent=j.error;return;}
  res.textContent = 'Logged ✓';
  document.getElementById('sp-qso-call').value='';
  document.getElementById('sp-qso-grid').value='';
  document.getElementById('sp-qso-notes').value='';
  refreshSpaceQsos();
}

async function deleteSpaceQso(id){
  await fetch('/space/qso/'+id,{method:'DELETE'});
  refreshSpaceQsos();
}

async function refreshSpaceQsos(){
  const r = await fetch('/space/qso');
  const j = await r.json();
  const table = document.getElementById('sp-qso-table');
  table.innerHTML = '<tr><th>Time</th><th>Sat</th><th>Call</th><th>Grid</th><th>Mode</th><th></th></tr>' +
    j.qsos.map(q => `<tr>
      <td>${q.ts.split('T')[1].split('.')[0]}</td><td>${escHtml(q.satellite)}</td><td>${escHtml(q.callsign)}</td>
      <td>${escHtml(q.their_grid||'')}</td><td>${q.mode}</td>
      <td><button class="btn" style="background:#21262d;font-size:11px;padding:2px 6px;margin:0" onclick="deleteSpaceQso(${q.id})">x</button></td>
    </tr>`).join('');
  const s = await (await fetch('/space/summary')).json();
  document.getElementById('sp-summary-line').textContent = `${s.total_qsos} QSOs`;
}

async function refreshSpace(){
  refreshSpacePasses();
  refreshSpaceMoon();
  refreshSpaceQsos();
}

// ── Phase 5.5: Astronomy Engine ─────────────────────────────────────────────

async function loadAstronomyPlanets(){
  const j = await (await fetch('/space/ops/astronomy/planets')).json();
  const tbl = document.getElementById('sp-planet-table');
  const starTbl = document.getElementById('sp-star-table');
  starTbl.style.display = 'none';
  document.getElementById('sp-astro-polar').style.display = 'none';
  document.getElementById('sp-identify-result').style.display = 'none';
  tbl.style.display = '';
  const upIcon = p => p.up ? '▲' : '▼';
  tbl.innerHTML = '<tr><th>Object</th><th>Az</th><th>El</th><th>Mag</th><th>Constellation</th></tr>' +
    j.planets.map(p => `<tr>
      <td><b>${p.name}</b></td>
      <td>${p.az}°</td>
      <td style="color:${p.up?'var(--green)':'var(--mut)'}">${upIcon(p)} ${p.el}°</td>
      <td>${p.mag != null ? p.mag.toFixed(1) : '—'}</td>
      <td>${p.constellation||'—'}</td>
    </tr>`).join('');
}

async function loadAstronomyStars(){
  const j = await (await fetch('/space/ops/astronomy/stars')).json();
  const tbl = document.getElementById('sp-star-table');
  document.getElementById('sp-planet-table').style.display = 'none';
  document.getElementById('sp-astro-polar').style.display = 'none';
  document.getElementById('sp-identify-result').style.display = 'none';
  tbl.style.display = '';
  tbl.innerHTML = '<tr><th>Name</th><th>Bayer</th><th>Az</th><th>El</th><th>Mag</th><th>Const.</th></tr>' +
    j.stars.map(s => `<tr>
      <td><b>${escHtml(s.name)}</b></td>
      <td style="color:var(--mut)">${escHtml(s.bayer||'')}</td>
      <td>${s.az}°</td><td>${s.el}°</td>
      <td>${s.mag.toFixed(1)}</td><td>${s.constellation}</td>
    </tr>`).join('');
}

async function loadAstronomyPolar(){
  document.getElementById('sp-planet-table').style.display = 'none';
  document.getElementById('sp-star-table').style.display = 'none';
  document.getElementById('sp-identify-result').style.display = 'none';
  const div = document.getElementById('sp-astro-polar');
  div.style.display = '';
  div.innerHTML = `<img src="/space/ops/astronomy/polar.svg?t=${Date.now()}" style="max-width:100%;height:auto" alt="Sky map">`;
}

checkStatus();
loadMode();
loadAprsFeed();
loadAprsStations();
loadDirewolfStatus();
