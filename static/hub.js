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
  sock.on('aprs', pkt => {
    const feed = document.getElementById('aprs-feed');
    const el = document.createElement('div');
    el.className = 'pkt';
    el.innerHTML = `<span class="ts">${pkt.ts}</span><span class="call">${pkt.from}&rarr;${pkt.to}</span> <span class="data">${escHtml(pkt.data)}</span>`;
    feed.prepend(el);
    if (feed.children.length > 200) feed.lastChild.remove();
  });
  sock.on('fd_qso', () => { if(currentMode==='fieldday') refreshFieldDay(); });
  sock.on('fd_qso_deleted', () => { if(currentMode==='fieldday') refreshFieldDay(); });
  sock.on('emcomm_log', () => { if(currentMode==='emcomm') refreshEmcomm(); });
  sock.on('emcomm_log_deleted', () => { if(currentMode==='emcomm') refreshEmcomm(); });
  sock.on('emcomm_message', () => { if(currentMode==='emcomm') refreshEmcomm(); });
  sock.on('emcomm_message_deleted', () => { if(currentMode==='emcomm') refreshEmcomm(); });
  sock.on('activity_mode', j => { applyMode(j.mode); });
} catch(e) { console.warn('Socket.IO init failed:', e); }

function tab(name, btn){
  document.querySelectorAll('.tab').forEach(t=>t.classList.remove('active'));
  document.querySelectorAll('nav button').forEach(b=>b.classList.remove('active'));
  document.getElementById('tab-'+name).classList.add('active');
  btn.classList.add('active');
  if(name==='status') checkStatus();
  if(name==='mesh') loadNodes();
  if(name==='activity'){ loadMode(); loadFdSettings(); loadEmcommIncident(); }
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

async function sendAprs(){
  const to  = document.getElementById('aprs-to').value.trim();
  const msg = document.getElementById('aprs-msg').value.trim();
  const res = document.getElementById('aprs-result');
  if(!to||!msg){res.textContent='Fill in both fields';return;}
  res.textContent='Sending…';
  const r = await fetch('/send',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({to,msg})});
  const j = await r.json();
  res.textContent = j.ok ? 'Sent ✓' : (j.error||'Error');
  if(j.ok) document.getElementById('aprs-msg').value='';
}

async function askLlm(){
  const prompt = document.getElementById('llm-prompt').value.trim();
  const out    = document.getElementById('llm-out');
  const status = document.getElementById('llm-status');
  if(!prompt) return;
  status.textContent='Thinking…'; out.textContent='';
  const r = await fetch('/llm',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({prompt})});
  const j = await r.json();
  status.textContent='';
  out.textContent = j.choices?.[0]?.message?.content ?? JSON.stringify(j,null,2);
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
    log.map(e => `<tr>
      <td>${e.ts.split('T')[1].split('.')[0]}</td><td>${escHtml(e.entry)}</td><td>${escHtml(e.logged_by)}</td>
      <td><button class="btn status-btn" onclick="deleteEmcommEntry(${e.id})">x</button></td>
    </tr>`).join('');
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

checkStatus();
loadMode();
