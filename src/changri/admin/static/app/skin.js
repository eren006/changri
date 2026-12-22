/* 只在手机 App 里打开后台页面时才加载（跟 skin.css 一起）：页面开头的大段说明先收起来，点右上角「说明」再看。 */
(function () {
  var p = document.querySelector('main .lede');
  if (!p || p.dataset.fold || p.querySelector('form,input,button') || p.textContent.trim().length < 60) return;
  p.dataset.fold = '1';
  p.hidden = true;
  p.id = p.id || 'lede';
  var b = document.createElement('button');
  b.type = 'button';
  b.className = 'lede-b';
  b.textContent = '说明';
  b.setAttribute('aria-expanded', 'false');
  b.setAttribute('aria-controls', p.id);
  b.onclick = function () {
    p.hidden = !p.hidden;
    b.setAttribute('aria-expanded', String(!p.hidden));
    b.textContent = p.hidden ? '说明' : '收起说明';
  };
  p.parentNode.insertBefore(b, p);
})();
