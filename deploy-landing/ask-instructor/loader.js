(function () {
  try {
    var K = 'llm_ask_invite', q = new URLSearchParams(location.search), c = q.get('ask');
    if (c !== null) {
      if (c === 'off') localStorage.removeItem(K); else localStorage.setItem(K, c);
      q.delete('ask');
      history.replaceState(null, '', location.pathname + (q.toString() ? '?' + q : '') + location.hash);
    }
    var invite = localStorage.getItem(K);
    if (!invite) return;
    var mod = window.__LLM_MODULE_ID__, ctl = new AbortController();
    setTimeout(function () { ctl.abort(); }, 3000);
    fetch('/api/ask/me?module=' + encodeURIComponent(mod), { headers: { 'X-Ask-Invite': invite }, cache: 'no-store', signal: ctl.signal })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (me) {
        if (!me || me.allowed !== true || typeof me.widget !== 'string') return;
        if (!/^\/ask-instructor\/[A-Za-z0-9._-]+\.js(\?v=[A-Za-z0-9._-]+)?$/.test(me.widget)) return;
        window.__LLM_ASK__ = { invite: invite, module: mod, me: me };
        var s = document.createElement('script');
        s.type = 'module';
        s.src = me.widget;
        document.body.appendChild(s);
      })
      .catch(function () {});
  } catch (e) {}
})();
