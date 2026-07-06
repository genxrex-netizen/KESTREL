# KO4KKS mesh-hub — UI Snapshot
**Generated:** 2026-07-05  
**Host:** KO4KKS-GoBox (Raspberry Pi 5, aarch64)  
**Service:** mesh-hub.service → http://127.0.0.1:5000  
**Public:** https://hub.ko4kks.radio (nginx TLS proxy)  
**Purpose:** Complete as-built UI snapshot for external redesign session.

---

## 1. FILE INVENTORY

No `templates/` directory — the HTML is rendered via `render_template_string(HTML)` inside `app.py`.

```
/home/ko4kks/mesh-hub/
├── app.py                     (15 KB, 2026-05-01 16:36)  ← HTML + all backend logic
└── static/
    ├── hub.js                 ( 5.2 KB, 2026-05-01 16:36)  ← all frontend JS
    └── socket.io.js           (49 KB,   2026-05-01 15:35)  ← vendored Socket.IO v4.7.5
```

No external CSS files. All styles are inline `<style>` in the HTML string in `app.py`.  
No `templates/` directory exists.  
No `ui-snapshot/` PNG directory was producible (Chromium headless ran but failed to write output — display-less Pi 5 environment).

---

## 2. FULL SOURCE

### `app.py` — HTML template (extracted from `HTML = """..."""` at line 228)

```html
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>KO4KKS Hub</title>
<script src="/static/socket.io.js"></script>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{background:#0d1117;color:#e6edf3;font-family:monospace;font-size:14px}
header{background:#161b22;border-bottom:1px solid #30363d;padding:10px 16px;display:flex;align-items:center;gap:16px}
header h1{font-size:16px;color:#58a6ff}
nav button{background:none;border:none;color:#8b949e;cursor:pointer;padding:6px 12px;font-family:monospace;font-size:13px;border-bottom:2px solid transparent}
nav button.active{color:#e6edf3;border-color:#58a6ff}
.tab{display:none;padding:16px}
.tab.active{display:block}
.panel{background:#161b22;border:1px solid #30363d;border-radius:6px;padding:12px;margin-bottom:12px}
#aprs-feed{height:360px;overflow-y:auto;font-size:12px;line-height:1.6}
.pkt{border-bottom:1px solid #21262d;padding:3px 0}
.pkt .ts{color:#8b949e;margin-right:8px}
.pkt .call{color:#58a6ff}
.pkt .data{color:#adbac7}
input,textarea{width:100%;background:#0d1117;border:1px solid #30363d;color:#e6edf3;padding:6px 8px;border-radius:4px;font-family:monospace;font-size:13px;margin-top:4px}
label{color:#8b949e;font-size:12px}
button.btn{background:#238636;border:none;color:#fff;padding:6px 14px;border-radius:4px;cursor:pointer;font-family:monospace;margin-top:8px}
button.btn:hover{background:#2ea043}
#llm-out,#cs-out{background:#0d1117;border:1px solid #30363d;border-radius:4px;padding:8px;min-height:80px;white-space:pre-wrap;margin-top:8px;font-size:12px;color:#adbac7}
.row{display:flex;gap:8px}
.row>*{flex:1}
#status-table{width:100%;border-collapse:collapse}
#status-table td,#status-table th{padding:6px 10px;border-bottom:1px solid #21262d;text-align:left}
#status-table th{color:#8b949e;font-weight:normal}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px}
.dot.ok{background:#3fb950}.dot.err{background:#f85149}
</style>
</head>
<body>
<header>
  <h1>KO4KKS Hub</h1>
  <nav>
    <button class="active" onclick="tab('aprs',this)">APRS</button>
    <button onclick="tab('llm',this)">LLM</button>
    <button onclick="tab('callsign',this)">Callsign</button>
    <button onclick="tab('mesh',this)">Mesh</button>
    <button onclick="tab('status',this)">Status</button>
  </nav>
  <span id="agw-status" style="margin-left:auto;font-size:12px;color:#8b949e">● disconnected</span>
</header>

<!-- APRS tab -->
<div id="tab-aprs" class="tab active">
  <div class="panel">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
      <span style="color:#8b949e;font-size:12px">Live packets</span>
      <button class="btn" style="background:#21262d;font-size:11px;padding:3px 8px" onclick="document.getElementById('aprs-feed').innerHTML=''">Clear</button>
    </div>
    <div id="aprs-feed"></div>
  </div>
  <div class="panel">
    <div style="color:#8b949e;font-size:12px;margin-bottom:8px">Send APRS message</div>
    <div class="row">
      <div><label>To callsign</label><input id="aprs-to" placeholder="KO4KKS-9"></div>
      <div><label>Message</label><input id="aprs-msg" placeholder="Hello from GoBox"></div>
    </div>
    <button class="btn" onclick="sendAprs()">Transmit</button>
    <span id="aprs-result" style="margin-left:12px;font-size:12px;color:#8b949e"></span>
  </div>
</div>

<!-- LLM tab -->
<div id="tab-llm" class="tab">
  <div class="panel">
    <label>Prompt</label>
    <textarea id="llm-prompt" rows="4" placeholder="Ask anything…"></textarea>
    <button class="btn" onclick="askLlm()">Ask</button>
    <span id="llm-status" style="margin-left:12px;font-size:12px;color:#8b949e"></span>
    <div id="llm-out"></div>
  </div>
</div>

<!-- Callsign tab -->
<div id="tab-callsign" class="tab">
  <div class="panel">
    <label>Callsign</label>
    <div class="row" style="align-items:flex-end">
      <input id="cs-input" placeholder="KO4KKS" style="flex:1">
      <button class="btn" onclick="lookupCall()" style="flex:0;white-space:nowrap;margin-top:0">Lookup</button>
    </div>
    <div id="cs-out"></div>
  </div>
</div>

<!-- Mesh tab -->
<div id="tab-mesh" class="tab">
  <div class="panel">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
      <span style="color:#8b949e;font-size:12px">Received messages</span>
      <button class="btn" style="background:#21262d;font-size:11px;padding:3px 8px" onclick="document.getElementById('mesh-feed').innerHTML=''">Clear</button>
    </div>
    <div id="mesh-feed" style="height:240px;overflow-y:auto;font-size:12px;line-height:1.6"></div>
  </div>
  <div class="panel">
    <div style="color:#8b949e;font-size:12px;margin-bottom:8px">Send message</div>
    <div class="row">
      <div><label>To (node ID or blank for broadcast)</label><input id="mesh-to" placeholder="!3a574a09 or leave blank"></div>
      <div><label>Message</label><input id="mesh-msg" placeholder="Hello mesh"></div>
    </div>
    <button class="btn" onclick="sendMesh()">Send</button>
    <span id="mesh-result" style="margin-left:12px;font-size:12px;color:#8b949e"></span>
  </div>
  <div class="panel">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
      <span style="color:#8b949e;font-size:12px">Nodes</span>
      <button class="btn" style="background:#21262d;font-size:11px;padding:3px 8px" onclick="loadNodes()">Refresh</button>
    </div>
    <div id="mesh-nodes" style="font-size:12px"></div>
  </div>
</div>

<!-- Status tab -->
<div id="tab-status" class="tab">
  <div class="panel">
    <table id="status-table">
      <tr><th>Service</th><th>Port</th><th>State</th></tr>
      <tr><td>direwolf</td><td>8010 / 8001</td><td id="s-direwolf">…</td></tr>
      <tr><td>aprs-ack</td><td>—</td><td id="s-aprsack">…</td></tr>
      <tr><td>hailo-ollama</td><td>8000</td><td id="s-ollama">…</td></tr>
      <tr><td>openwebui</td><td>8080</td><td id="s-openwebui">…</td></tr>
      <tr><td>kiwix</td><td>8888</td><td id="s-kiwix">…</td></tr>
      <tr><td>calibre</td><td>8083</td><td id="s-calibre">…</td></tr>
      <tr><td>jellyfin</td><td>8096</td><td id="s-jellyfin">…</td></tr>
      <tr><td>nginx</td><td>80 / 443</td><td id="s-nginx">…</td></tr>
    </table>
    <button class="btn" style="margin-top:12px" onclick="checkStatus()">Refresh</button>
  </div>
</div>

<script src="/static/hub.js"></script>
</body>
</html>
```

---

### `static/hub.js` — full source

```javascript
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
} catch(e) { console.warn('Socket.IO init failed:', e); }

function tab(name, btn){
  document.querySelectorAll('.tab').forEach(t=>t.classList.remove('active'));
  document.querySelectorAll('nav button').forEach(b=>b.classList.remove('active'));
  document.getElementById('tab-'+name).classList.add('active');
  btn.classList.add('active');
  if(name==='status') checkStatus();
  if(name==='mesh') loadNodes();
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

checkStatus();
```

---

### `static/socket.io.js` — vendored library (not pasted — 49 KB minified)

```
Socket.IO v4.7.5
(c) 2014-2024 Guillermo Rauch — MIT License
Served locally at /static/socket.io.js (HTTP 200 confirmed)
No CDN. Fully offline.
```

---

## 3. STYLE EXTRACTION

### Color palette (deduplicated)

| Color | Value | Count | Usage |
|-------|-------|-------|-------|
| Page background | `#0d1117` | 4 | `body` bg, `input`/`textarea` bg, `#llm-out`/`#cs-out` bg, `.btn` muted variant |
| Panel / header bg | `#161b22` | 3 | `header` bg, `.panel` bg |
| Muted border | `#30363d` | 5 | `header` border, `.panel` border, `input`/`textarea` border, `#llm-out`/`#cs-out` border |
| Divider / dark btn | `#21262d` | 3 | `.pkt` border, `#status-table` row borders, inline Clear/Refresh button bg |
| Primary text | `#e6edf3` | 3 | `body` color, `nav button.active` color, `input`/`textarea` color |
| Secondary text | `#8b949e` | 10+ | labels, `.pkt .ts`, `nav button` default, `#agw-status`, inline spans |
| Body text / data | `#adbac7` | 2 | `.pkt .data`, `#llm-out`/`#cs-out` color |
| Accent blue | `#58a6ff` | 3 | `header h1`, `nav button.active` underline, `.pkt .call` |
| Green (success) | `#3fb950` | 2 | `.dot.ok`, JS `agw-status` on connect |
| Green (button) | `#238636` | 1 | `button.btn` background |
| Green (btn hover) | `#2ea043` | 1 | `button.btn:hover` |
| Red (error) | `#f85149` | 2 | `.dot.err`, JS `agw-status` on disconnect |
| White | `#fff` | 1 | `button.btn` text |

**Theme:** GitHub Dark (`#0d1117` / `#161b22` layered surfaces, `#58a6ff` blue accent).  
**No named colors. No rgb(). No CSS custom properties/variables.**

### Typography

| Property | Value | Applied to |
|----------|-------|-----------|
| `font-family` | `monospace` | `body`, `nav button`, `input`, `textarea`, `button.btn` |
| `font-size` | `14px` | `body` base |
| `font-size` | `16px` | `header h1` |
| `font-size` | `13px` | `nav button`, `input`, `textarea` |
| `font-size` | `12px` | `.pkt`, `label`, various inline spans, `#aprs-feed`, `#mesh-feed`, `#llm-out`, `#cs-out` |
| `font-size` | `11px` | inline Clear/Refresh buttons |
| `line-height` | `1.6` | `#aprs-feed`, `#mesh-feed` (inline) |
| `font-weight` | `normal` | `#status-table th` |

**No Google Fonts. No external font resources. Monospace stack only (system font).**

### Spacing / layout patterns

| Pattern | Value |
|---------|-------|
| Header padding | `10px 16px` |
| Header gap (flex) | `16px` |
| Tab content padding | `16px` |
| Panel padding | `12px` |
| Panel margin-bottom | `12px` |
| Row gap (flex) | `8px` |
| Input padding | `6px 8px` |
| Input margin-top | `4px` |
| Button padding (main) | `6px 14px` |
| Button padding (small) | `3px 8px` |
| Button margin-top | `8px` |
| Status dot size | `8px × 8px` |
| Status dot margin-right | `6px` |
| Table cell padding | `6px 10px` |
| Packet padding | `3px 0` |
| Timestamp margin-right | `8px` |

### Border-radius values

| Value | Applied to |
|-------|-----------|
| `6px` | `.panel` |
| `4px` | `input`, `textarea`, `button.btn`, `#llm-out`, `#cs-out` |
| `50%` | `.dot` (status indicator circle) |

### External resources

| Resource | Type | External? |
|----------|------|-----------|
| `/static/socket.io.js` | JS library | **NO** — vendored locally |
| `/static/hub.js` | JS app | **NO** — local |
| `https://www.hamdb.org/ws/<call>/json` | API call | **YES** — callsign lookup hits hamdb.org. Made server-side by Flask `/callsign/<call>` route, not from the browser. Browser only calls `/callsign/<call>` on this server. |

**Zero browser-side external requests.**

### Inline `style=` attributes (complete list)

| Element | Inline style | Tab |
|---------|-------------|-----|
| `#agw-status` `<span>` | `margin-left:auto;font-size:12px;color:#8b949e` | header (always visible) |
| APRS "Live packets" label `<div>` | `display:flex;justify-content:space-between;align-items:center;margin-bottom:8px` | APRS |
| APRS "Live packets" `<span>` | `color:#8b949e;font-size:12px` | APRS |
| APRS Clear `<button>` | `background:#21262d;font-size:11px;padding:3px 8px` | APRS |
| APRS "Send APRS message" `<div>` | `color:#8b949e;font-size:12px;margin-bottom:8px` | APRS |
| `#aprs-result` `<span>` | `margin-left:12px;font-size:12px;color:#8b949e` | APRS |
| `#llm-status` `<span>` | `margin-left:12px;font-size:12px;color:#8b949e` | LLM |
| Callsign `.row` `<div>` | `align-items:flex-end` | Callsign |
| `#cs-input` `<input>` | `flex:1` | Callsign |
| Callsign Lookup `<button>` | `flex:0;white-space:nowrap;margin-top:0` | Callsign |
| Mesh "Received messages" header `<div>` | `display:flex;justify-content:space-between;align-items:center;margin-bottom:8px` | Mesh |
| Mesh "Received messages" `<span>` | `color:#8b949e;font-size:12px` | Mesh |
| Mesh Clear `<button>` | `background:#21262d;font-size:11px;padding:3px 8px` | Mesh |
| `#mesh-feed` `<div>` | `height:240px;overflow-y:auto;font-size:12px;line-height:1.6` | Mesh |
| Mesh "Send message" `<div>` | `color:#8b949e;font-size:12px;margin-bottom:8px` | Mesh |
| `#mesh-result` `<span>` | `margin-left:12px;font-size:12px;color:#8b949e` | Mesh |
| Mesh Nodes header `<div>` | `display:flex;justify-content:space-between;align-items:center;margin-bottom:8px` | Mesh |
| Mesh Nodes `<span>` | `color:#8b949e;font-size:12px` | Mesh |
| Mesh Nodes Refresh `<button>` | `background:#21262d;font-size:11px;padding:3px 8px` | Mesh |
| `#mesh-nodes` `<div>` | `font-size:12px` | Mesh |
| Status Refresh `<button>` | `margin-top:12px` | Status |
| JS-injected SNR `<span>` in mesh feed | `color:#8b949e` | Mesh (runtime) |
| JS-injected node ID `<span>` in mesh nodes | `color:#8b949e` | Mesh (runtime) |

---

## 4. STRUCTURE & BEHAVIOR MAP

### Global layout

```
<body>
  <header>                          ← sticky top bar, flex row
    <h1>KO4KKS Hub</h1>
    <nav>                           ← tab buttons
      <button.active> APRS
      <button> LLM
      <button> Callsign
      <button> Mesh
      <button> Status
    </nav>
    <span#agw-status>               ← Socket.IO connection indicator
  </header>
  <div#tab-aprs.tab.active>         ← only one .tab has .active at a time
  <div#tab-llm.tab>
  <div#tab-callsign.tab>
  <div#tab-mesh.tab>
  <div#tab-status.tab>
```

Tab switching: `tab(name, btn)` in hub.js removes `.active` from all `.tab` divs and all `nav button`s, then adds `.active` to the target.  
Side effects on tab switch: opening **Status** auto-calls `checkStatus()`; opening **Mesh** auto-calls `loadNodes()`.

---

### Tab: APRS

**DOM layout:**
```
#tab-aprs.tab
  .panel
    div[flex header]
      span "Live packets"          ← label
      button.btn (Clear)           ← clears #aprs-feed innerHTML
    #aprs-feed                     ← 360px scrollable, prepend-only
      .pkt (repeated)
        span.ts                    ← HH:MM:SS
        span.call                  ← FROM→TO
        span.data                  ← packet info string
  .panel
    div "Send APRS message"
    .row
      div > label + #aprs-to       ← input: destination callsign
      div > label + #aprs-msg      ← input: message text
    button.btn (Transmit)          ← calls sendAprs()
    #aprs-result                   ← inline status text
```

**JS behavior:**
- Packets arrive via Socket.IO event `aprs` (pushed by server when Direwolf journal emits).  
- Packet fields: `{from, to, data, ts}`.  
- Feed capped at 200 items (`feed.lastChild.remove()` when over).  
- Transmit: `POST /send` `{to, msg}` → `{ok:true}` or `{error}`.  
- On success, clears `#aprs-msg` input.

**Flask endpoints called:**
- `POST /send` — sends AX.25 UI frame via KISS to Direwolf.

**JS DOM IDs required:**
`aprs-feed`, `aprs-to`, `aprs-msg`, `aprs-result`

---

### Tab: LLM

**DOM layout:**
```
#tab-llm.tab
  .panel
    label "Prompt"
    #llm-prompt (textarea, 4 rows)
    button.btn (Ask)               ← calls askLlm()
    #llm-status                    ← "Thinking…" / cleared on response
    #llm-out                       ← response text, pre-wrap, min 80px
```

**JS behavior:**
- `POST /llm` `{prompt}` → OpenAI-format response.  
- Displays `choices[0].message.content` or raw JSON if format unexpected.  
- No polling — single request/response.  
- No streaming (server uses `stream: false`).

**Flask endpoints called:**
- `POST /llm` — proxies to hailo-ollama at `http://127.0.0.1:8000/v1/chat/completions`, model `qwen2.5-coder:1.5b`, 120s timeout.

**JS DOM IDs required:**
`llm-prompt`, `llm-out`, `llm-status`

---

### Tab: Callsign

**DOM layout:**
```
#tab-callsign.tab
  .panel
    label "Callsign"
    .row[align-items:flex-end]
      #cs-input (input, flex:1)    ← callsign to look up
      button.btn (Lookup)          ← calls lookupCall(), flex:0
    #cs-out                        ← pre-formatted text result
```

**JS behavior:**
- `GET /callsign/<call>` → hamdb JSON.  
- If `j.hamdb.callsign` present, renders formatted multi-line text (Call, Name, Class, Grid, QTH, Expires).  
- Otherwise falls back to `JSON.stringify(j, null, 2)`.

**Flask endpoints called:**
- `GET /callsign/<call>` — server-side proxy to `https://www.hamdb.org/ws/<call>/json`. **Requires internet access on the Pi.** Will fail in offline/hotspot-only mode.

**JS DOM IDs required:**
`cs-input`, `cs-out`

---

### Tab: Mesh

**DOM layout:**
```
#tab-mesh.tab
  .panel                           ← receive feed
    div[flex header]
      span "Received messages"
      button.btn (Clear)
    #mesh-feed                     ← 240px scrollable, prepend-only
      .pkt (repeated, injected by JS)
        span.ts
        span.call  FROM→TO
        span.data  message text
        span[color:#8b949e] [SNR x] (optional)
  .panel                           ← send
    div "Send message"
    .row
      div > label + #mesh-to       ← input: node ID or blank for broadcast
      div > label + #mesh-msg      ← input: message
    button.btn (Send)              ← calls sendMesh()
    #mesh-result                   ← inline status
  .panel                           ← node list
    div[flex header]
      span "Nodes"
      button.btn (Refresh)         ← calls loadNodes()
    #mesh-nodes                    ← injected node divs
```

**JS behavior:**
- Incoming messages: Socket.IO event `mesh`, fields `{from, to, msg, snr, ts}`. Prepended to `#mesh-feed`.  
- Send: `POST /mesh/send` `{to, msg}` — `to` is node ID string or `^all` for broadcast.  
- On success, clears `#mesh-msg`.  
- Node list: `GET /mesh/nodes` → `{nodes: [{id, name, short, snr, bat, lat, lon}]}`. Renders as `.pkt` divs with coordinates if available.  
- `loadNodes()` auto-fires on tab open.

**Flask endpoints called:**
- `POST /mesh/send`
- `GET /mesh/nodes`

**JS DOM IDs required:**
`mesh-feed`, `mesh-to`, `mesh-msg`, `mesh-result`, `mesh-nodes`

---

### Tab: Status

**DOM layout:**
```
#tab-status.tab
  .panel
    #status-table (table)
      thead: Service | Port | State
      tbody rows (8 services):
        direwolf     | 8010 / 8001 | #s-direwolf
        aprs-ack     | —           | #s-aprsack
        hailo-ollama | 8000        | #s-ollama
        openwebui    | 8080        | #s-openwebui
        kiwix        | 8888        | #s-kiwix
        calibre      | 8083        | #s-calibre
        jellyfin     | 8096        | #s-jellyfin
        nginx        | 80 / 443    | #s-nginx
    button.btn (Refresh)           ← calls checkStatus()
```

**JS behavior:**
- `checkStatus()` fires on page load AND every time Status tab is opened.  
- Parallel `fetch` for all 8 `/status/<svc>` endpoints.  
- Each `<td>` gets injected: `<span class="dot ok|err"></span>active|inactive`.  
- No polling interval — manual Refresh only (plus on-tab-open).

**Flask endpoints called (8 routes, all `GET`):**
- `/status/direwolf`
- `/status/aprs-ack`
- `/status/hailo-ollama`
- `/status/openwebui`
- `/status/kiwix`
- `/status/calibre`
- `/status/jellyfin`
- `/status/nginx`

**JS DOM IDs required:**
`status-table`, `s-direwolf`, `s-aprsack`, `s-ollama`, `s-openwebui`, `s-kiwix`, `s-calibre`, `s-jellyfin`, `s-nginx`

---

### Complete JS ↔ DOM contract

All element IDs the JavaScript reads or writes — these **must be preserved** in any redesign:

| ID | Type | Tab | JS operations |
|----|------|-----|---------------|
| `agw-status` | `<span>` | header | `.textContent`, `.style.color` (Socket.IO connect/disconnect) |
| `aprs-feed` | `<div>` | APRS | `prepend()`, `children.length`, `lastChild.remove()`, `innerHTML=''` |
| `aprs-to` | `<input>` | APRS | `.value` |
| `aprs-msg` | `<input>` | APRS | `.value`, `.value=''` |
| `aprs-result` | `<span>` | APRS | `.textContent` |
| `llm-prompt` | `<textarea>` | LLM | `.value` |
| `llm-out` | `<div>` | LLM | `.textContent` |
| `llm-status` | `<span>` | LLM | `.textContent` |
| `cs-input` | `<input>` | Callsign | `.value` |
| `cs-out` | `<div>` | Callsign | `.textContent` |
| `mesh-feed` | `<div>` | Mesh | `prepend()`, `innerHTML=''` |
| `mesh-to` | `<input>` | Mesh | `.value` |
| `mesh-msg` | `<input>` | Mesh | `.value`, `.value=''` |
| `mesh-result` | `<span>` | Mesh | `.textContent` |
| `mesh-nodes` | `<div>` | Mesh | `.textContent`, `.innerHTML` |
| `s-direwolf` | `<td>` | Status | `.innerHTML` |
| `s-aprsack` | `<td>` | Status | `.innerHTML` |
| `s-ollama` | `<td>` | Status | `.innerHTML` |
| `s-openwebui` | `<td>` | Status | `.innerHTML` |
| `s-kiwix` | `<td>` | Status | `.innerHTML` |
| `s-calibre` | `<td>` | Status | `.innerHTML` |
| `s-jellyfin` | `<td>` | Status | `.innerHTML` |
| `s-nginx` | `<td>` | Status | `.innerHTML` |
| `tab-aprs` | `<div>` | — | `.classList.add/remove('active')` |
| `tab-llm` | `<div>` | — | `.classList.add/remove('active')` |
| `tab-callsign` | `<div>` | — | `.classList.add/remove('active')` |
| `tab-mesh` | `<div>` | — | `.classList.add/remove('active')` |
| `tab-status` | `<div>` | — | `.classList.add/remove('active')` |

**CSS class contracts** (JS adds/removes these — must exist in redesign):

| Class | Applied to | Purpose |
|-------|-----------|---------|
| `.tab` | `<div>` wrappers | `display:none` by default |
| `.tab.active` | active tab | `display:block` |
| `.active` | `nav button` | active tab underline style |
| `.pkt` | packet/node rows | border-bottom row style |
| `.ts` | timestamp `<span>` | muted color |
| `.call` | callsign `<span>` | accent blue color |
| `.data` | data `<span>` | body text color |
| `.dot` | status indicator | 8px circle |
| `.dot.ok` | active service | green fill |
| `.dot.err` | inactive/error | red fill |
| `.btn` | action buttons | green button style |
| `.panel` | content card | dark bg, border, rounded |
| `.row` | flex input rows | horizontal layout |

---

## 5. RUNTIME CHECK

**curl http://127.0.0.1:5000/ `<head>` contents (verbatim):**

```html
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>KO4KKS Hub</title>
<script src="/static/socket.io.js"></script>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{background:#0d1117;color:#e6edf3;font-family:monospace;font-size:14px}
... (full inline CSS — see Section 2)
</style>
</head>
```

**Static asset HTTP responses:**

| Asset | URL | Status |
|-------|-----|--------|
| `/static/hub.js` | http://127.0.0.1:5000/static/hub.js | **200 OK** |
| `/static/socket.io.js` | http://127.0.0.1:5000/static/socket.io.js | **200 OK** |

**Screenshots:** Chromium is present (`/usr/bin/chromium`) but headless `--screenshot` mode failed to produce output (no display server, Pi 5 environment). No PNGs generated.

---

## 6. CONSTRAINTS (copy verbatim into redesign session)

- **Offline-first:** redesign must have zero external requests. No CDN links, no Google Fonts, no remote JS. All assets must be served from `/static/`.
- **Dual-access:** served both via nginx (`https://hub.ko4kks.radio`) and raw `http://<ip>:5000` from a Wi-Fi hotspot — no absolute URLs anywhere in HTML or JS.
- **Jinja2 gotcha:** `<`, `>`, `&` inside inline `<script>` blocks in `render_template_string()` get HTML-escaped. JavaScript lives safest in `/static/hub.js`, not inline in the template. Do not move JS back inline.
- **Flask endpoints and WebSocket paths must not change.** All IDs listed in the JS ↔ DOM contract table (Section 4) must be preserved exactly.
- **Socket.IO:** `socket.io.js` is vendored at `static/socket.io.js` (v4.7.5). Do not replace with a CDN version.
- **No templates directory:** HTML is currently a Python string (`HTML = """..."""`) in `app.py` passed to `render_template_string()`. The redesign may introduce a proper `templates/index.html` file and switch to `render_template('index.html')` — this is the recommended path and requires no Flask route changes.
- **Callsign lookup is server-proxied:** the browser calls `/callsign/<call>` (local), not hamdb.org directly. This will fail in fully offline mode — acceptable known limitation.
- **No install budget:** do not add npm, webpack, or build steps. Plain HTML/CSS/JS only.
