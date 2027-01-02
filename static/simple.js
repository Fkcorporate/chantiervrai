/* Mode simple : lecture à voix haute de l'écran et réglage « Affichage » */
(function () {
  var box = document.querySelector('.smp');
  if (!box) return;
  var say = box.querySelector('[data-smp-say]');
  var synth = window.speechSynthesis;
  if (say && synth && window.SpeechSynthesisUtterance) {
    say.hidden = false;
    var lang = (document.documentElement.lang || 'fr').slice(0, 2) === 'en' ? 'en-US' : 'fr-FR';
    say.addEventListener('click', function () {
      if (synth.speaking) { synth.cancel(); say.classList.remove('on'); return; }
      var u = new SpeechSynthesisUtterance(box.getAttribute('data-say') || '');
      u.lang = lang; u.rate = 0.95;
      var v = (synth.getVoices() || []).filter(function (x) { return (x.lang || '').slice(0, 2) === lang.slice(0, 2); })[0];
      if (v) u.voice = v;
      u.onend = u.onerror = function () { say.classList.remove('on'); };
      say.classList.add('on');
      synth.speak(u);
    });
    window.addEventListener('pagehide', function () { synth.cancel(); });
  }
  var dlg = document.getElementById('smp-sheet');
  var open = box.querySelector('[data-smp-open]');
  if (dlg && open) {
    open.addEventListener('click', function () {
      if (dlg.showModal) dlg.showModal(); else dlg.setAttribute('open', '');
    });
    dlg.addEventListener('click', function (e) {
      if (e.target === dlg || e.target.closest('[data-smp-close]')) { if (dlg.close) dlg.close(); else dlg.removeAttribute('open'); }
    });
  }
})();
