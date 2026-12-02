(function () {
  'use strict';
  var nextId = 0, pending = Object.create(null), activeChat = null, voiceOn = false;
  var body = document.body;
  var isDashboard = !!document.getElementById('app');
  var input = document.getElementById('q');

  function toast(message) {
    var e = document.getElementById('toast');
    if (!e) return;
    e.textContent = String(message || '');
    e.className = 'on';
    clearTimeout(toast.timer);
    toast.timer = setTimeout(function () { e.className = ''; }, 2800);
  }
  function request(method, data) {
    return new Promise(function (resolve) {
      if (!window.neoBridge) { resolve({ok:false,error:'NEO connection is not ready.'}); return; }
      var req = String(++nextId);
      pending[req] = resolve;
      window.neoBridge.call(JSON.stringify({req:req,method:method,data:data || {}}));
    });
  }
  function setState(state) {
    var clean = String(state || 'IDLE').toLowerCase();
    if (typeof window.setS==='function') window.setS(clean); else body.setAttribute('data-s', clean);
    var label = document.getElementById('stx');
    if (label) label.textContent = ({idle:'NEO · ready',listening:'Listening…',thinking:'Thinking…',working:'Working…',speaking:'Speaking…',offline:'NEO · offline'})[clean] || clean;
  }
  function showChat() {
    if (isDashboard && typeof window.go === 'function') window.go('chat');
    if (!isDashboard) {
      var neo = document.getElementById('neo');
      if (neo) neo.classList.add('open');
      if (typeof window.go === 'function') window.go('chat');
    }
  }
  function addChatPair(text) {
    showChat();
    if (isDashboard && Array.isArray(window.MS)) {
      window.MS.push([String(text), 'me'], ['', 'ai']);
      window.go('chat');
      return {set:function(value){window.MS[window.MS.length-1][0]=String(value);window.go('chat');}, index:window.MS.length-1};
    }
    if (Array.isArray(window.CH)) {
      window.CH.push({r:'me',t:String(text)},{r:'ai',t:''});
      if (typeof window.render==='function') window.render(false);
      var ix=window.CH.length-1;
      return {set:function(value){window.CH[ix].t=String(value);if(typeof window.render==='function')window.render(false);},index:ix};
    }
    return {set:function(){}};
  }
  function ask(text) {
    text = String(text || '').trim();
    if (!text) return;
    var bubble = addChatPair(text);
    activeChat = bubble;
    setState('THINKING');
    request('chat.send', {text:text}).then(function (result) {
      if (!result || result.ok !== true) {
        bubble.set((result && result.error) || 'NEO could not complete that request.');
        setState('IDLE');
      } else if (result.reply && (!activeChat || activeChat === bubble)) {
        bubble.set(result.reply);
        setState('IDLE');
      }
      if(activeChat===bubble) activeChat=null;
    });
  }
  function voiceToggle() {
    request(voiceOn ? 'voice.local.stop' : 'voice.local.start', {}).then(function (r) {
      if (!r || r.ok !== true) toast((r && r.error) || 'Local voice could not start.');
      else { voiceOn = true; setState('LISTENING'); toast('Local voice is listening.'); }
    });
  }
  window.neoAsk = ask;
  window.neoVoiceToggle = voiceToggle;
  window.neoRefreshTelemetry = function () {
    request('telemetry', {}).then(function (r) {
      var t=r && r.telemetry;
      if (!t) return;
      var values={cpu:Number(t.cpu)||0,ram:Number(t.ram_pct)||0,gpu:null};
      if (window.D) {
        Object.keys(window.D).forEach(function(k){var v=values[k];if(v===null)return;window.D[k]=Array(window.D[k].length || 24).fill(v);});
      }
      Object.keys(values).forEach(function(k){
        var v=values[k];
        document.querySelectorAll('[data-val="'+k+'"],[data-v="'+k+'"]').forEach(function(e){e.textContent=v===null?'Unavailable':Math.round(v)+'%';});
        document.querySelectorAll('[data-sp="'+k+'"]').forEach(function(e){if(v!==null && window.spark && window.D)e.innerHTML=window.spark(window.D[k]);});
      });
      document.querySelectorAll('[data-val="gpu"],[data-v="gpu"]').forEach(function(e){e.textContent='Unavailable';});
    });
  };

  function actionFor(button) {
    var d=button.dataset || {};
    if (d.ask) { ask(d.ask); return true; }
    if (d.s) { toast('NEO state follows real voice and task activity.'); return true; }
    if (d.app) { ask('Open '+d.app); return true; }
    if (d.t==='mic' || d.t==='Mic test') { voiceToggle(); return true; }
    if (d.t==='Reset') { request('ui.reset',{}).then(function(r){toast(r.ok?'Position reset':r.error);}); return true; }
    if (d.t==='Search') {
      var q=window.prompt('Search for a file name');
      if(q) request('files.search',{query:q}).then(function(r){toast(r.ok?(r.hits||[]).length+' matches found':r.error);});
      return true;
    }
    if (d.t==='Preview' || d.t==='Recent') { ask('Show recent files'); return true; }
    if (d.t==='pin') {
      var enabled=button.getAttribute('aria-checked')!=='true';
      request('ui.top',{enabled:enabled}).then(function(r){if(!r.ok)toast(r.error);});
      return true;
    }
    if (button.classList.contains('sw')) {
      var on=button.getAttribute('aria-checked')!=='true';
      if(d.t==='cam') {
        button.setAttribute('aria-checked',String(on));
        request('ui.gesture',{enabled:on}).then(function(r){if(!r.ok)toast(r.error);else toast(on?'Gesture control enabled':'Gesture control disabled');});
        return true;
      }
      if(d.t==='pin') return true;
      return false;
    }
    if (d.del!==undefined) { toast('This saved item is not available in NEO memory.'); return true; }
    if (d.t==='theme') { request('theme.get',{}).then(function(r){ if(r.ok) request('theme.set',{accent:r.accent==='#438bfa'?'#26e0d6':'#438bfa'}).then(function(x){toast(x.ok?'Theme saved':x.error);}); else toast(r.error); }); return true; }
    if (d.t==='Calibrate') { toast('Gesture calibration is not available in this build.'); return true; }
    if (d.t) { toast('Use the command bar for “'+d.t+'”.'); return true; }
    return false;
  }

  document.addEventListener('submit',function(e){
    if(e.target && (e.target.id==='f')) {e.preventDefault();e.stopImmediatePropagation();var text=input.value;input.value='';ask(text);}
  },true);
  document.addEventListener('keydown',function(e){
    if(e.target===input && e.key==='Enter') {e.preventDefault();e.stopImmediatePropagation();var text=input.value;input.value='';ask(text);}
  },true);
  document.addEventListener('click',function(e){
    var button=e.target && e.target.closest ? e.target.closest('button') : null;
    if(!button)return;
    if(button.id==='mic') {e.preventDefault();e.stopImmediatePropagation();voiceToggle();return;}
    if(button.id==='ex' || button.id==='av') {var expand=!(document.getElementById('neo')||{}).classList.contains('open');request('ui.expand',{expanded:expand});return;}
    if(isDashboard && (button.id==='orb' || button.closest('#orb'))) {request('ui.companion',{});return;}
    if(button.id==='send' || button.id==='snd') {e.preventDefault();e.stopImmediatePropagation();if(button.dataset.busy==='true'){request('chat.stop',{});setState('IDLE');}else{var text=input && input.value; if(input)input.value='';ask(text);}return;}
    if(button.id==='tray' || button.id==='hide') {e.preventDefault();e.stopImmediatePropagation();request('ui.tray',{});return;}
    if(button.id==='quit') {e.preventDefault();e.stopImmediatePropagation();request('ui.exit',{});return;}
    if(button.id==='pin') {e.preventDefault();e.stopImmediatePropagation();var on=button.textContent.indexOf('off')>=0;request('ui.top',{enabled:on}).then(function(){button.textContent='Always on top: '+(on?'on':'off');});return;}
    if(button.id==='dashboard') {e.preventDefault();e.stopImmediatePropagation();request('ui.dashboard',{});return;}
    if(button.id==='companion') {e.preventDefault();e.stopImmediatePropagation();request('ui.companion',{});return;}
    if(button.id==='mk' || button.closest('#mk')) {e.preventDefault();e.stopImmediatePropagation();request('ui.companion',{});return;}
    if(actionFor(button)) {e.preventDefault();e.stopImmediatePropagation();}
  },true);
  document.addEventListener('neo:response',function(e){
    var env=e.detail||{},done=pending[env.req];
    if(done){delete pending[env.req];done(env.data||{});}
  });
  document.addEventListener('neo:event',function(e){
    var ev=e.detail||{},data=ev.data||{};
    if(ev.type==='chat.delta' && activeChat) activeChat.set(data.text || '');
    if(ev.type==='jarvis.state' || ev.type==='state') setState(data.state);
    if(ev.type==='voice.local.state') {voiceOn=String(data.state||'').toUpperCase()==='LISTENING';setState(voiceOn?'LISTENING':'IDLE');}
    if(ev.type==='voice.local.error') {voiceOn=false;setState('IDLE');toast(data.error||'Voice error');}
    if(ev.type==='voice.local.transcript' && data.text) toast('Heard: '+data.text);
    if(ev.type==='gesture.status') toast(data.message||data.state||'Gesture status updated');
  });
  if (window.QWebChannel && window.qt && qt.webChannelTransport) {
    new QWebChannel(qt.webChannelTransport,function(channel){
      window.neoBridge=channel.objects.neo;
      window.neoBridge.response.connect(function(raw){try{var e=JSON.parse(raw);document.dispatchEvent(new CustomEvent('neo:response',{detail:e}));}catch(_){}});
      window.neoBridge.event.connect(function(raw){try{var e=JSON.parse(raw);document.dispatchEvent(new CustomEvent('neo:event',{detail:e}));}catch(_){}});
      request('status',{}).then(function(r){if(r.ok===false)setState('OFFLINE');});
      window.neoRefreshTelemetry();
    });
  }
  setInterval(function(){
    if(document.hidden)return;
    if(isDashboard ? (window.cur==='home'||window.cur==='sys') : window.cur==='sys') window.neoRefreshTelemetry();
  },5000);
}());
