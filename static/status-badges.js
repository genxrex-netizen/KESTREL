// Shared connectivity status-badge row (SMS/APRS/MESH/WAN), used on all three tiers' home pages.
// Tier-aware: reads body[data-tier] (set by every template, see gobox.css) to hit the right
// per-tier /api/connectivity route, since gobox-portal's nginx config only proxies "/" (-> /g/)
// and "/t/" for the WiFi AP -- an absolute unprefixed fetch would 404 or hit the wrong tier there.
(function(){
  function apiBase(){
    const tier = document.body.dataset.tier;
    if(tier === 'trusted') return '/t';
    if(tier === 'guest') return '/g';
    return '';
  }

  function setBadge(id, ok, label, detail){
    const el = document.getElementById(id);
    if(!el) return;
    el.textContent = '● ' + label;
    el.style.color = ok === null ? 'var(--mut)' : (ok ? 'var(--ok)' : 'var(--err)');
    el.title = detail || '';
  }

  const IDS = ['badge-sms', 'badge-aprs', 'badge-mesh', 'badge-wan'];

  async function refresh(){
    try{
      const r = await fetch(apiBase() + '/api/connectivity');
      const j = await r.json();
      // SMS/Battle-Short doctrine states: DARK (no modem provisioned yet, not a failure) is
      // neutral/unknown, not red; SMS-ONLY and BATTLE-SHORT are the two "working" states.
      const smsOk = (j.state === 'DARK') ? null : (j.state === 'SMS-ONLY' || j.state === 'BATTLE-SHORT');
      setBadge('badge-sms', smsOk, 'SMS', j.reason || j.state || '');
      setBadge('badge-aprs', j.aprs ? j.aprs.up : null, 'APRS', j.aprs ? j.aprs.detail : '');
      setBadge('badge-mesh', j.mesh ? j.mesh.up : null, 'MESH', j.mesh ? j.mesh.detail : '');
      setBadge('badge-wan', j.wan ? j.wan.up : null, 'WAN', j.wan ? j.wan.detail : '');
    } catch(e){
      IDS.forEach(id => setBadge(id, null, id.replace('badge-','').toUpperCase(), 'status check failed'));
    }
  }

  document.addEventListener('DOMContentLoaded', () => {
    if(!document.getElementById('badge-sms')) return;
    refresh();
    setInterval(refresh, 15000);
  });
})();
