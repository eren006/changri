// 只在 iPhone / iPad 的浏览器里打开后台网页时才加载（admin/__init__.py 的 ios_tip）：告诉人有手机版。点 × 30 天不再出
(function(){'use strict';
try{if(navigator.standalone||window.top!==window||Date.now()-(+localStorage.getItem('iostip')||0)<30*864e5)return}catch(e){return}
var d=document.createElement('div');d.setAttribute('role','status');
d.style.cssText='position:fixed;left:12px;right:12px;bottom:calc(12px + env(safe-area-inset-bottom));z-index:99;display:flex;align-items:center;gap:8px;padding:8px 8px 8px 18px;border-radius:18px;background:#2b2412;color:#fdf8ea;font:16px/1.4 system-ui,sans-serif;box-shadow:0 8px 28px rgba(0,0,0,.35)';
var s=document.createElement('span');s.textContent='iPhone 有手机版，能放到主屏幕';s.style.cssText='flex:1;min-width:0';
var a=document.createElement('a');a.href='/m';a.textContent='打开';a.style.cssText='flex:none;min-height:44px;display:inline-flex;align-items:center;padding:0 18px;border-radius:14px;background:#d4a94a;color:#2b2412;font-weight:600;text-decoration:none';
var x=document.createElement('button');x.type='button';x.textContent='×';x.setAttribute('aria-label','不用了');x.style.cssText='flex:none;width:44px;height:44px;border:0;background:none;color:#fdf8ea;font-size:24px;line-height:1;padding:0;margin:0;min-height:0;box-shadow:none';
x.onclick=function(){try{localStorage.setItem('iostip',Date.now())}catch(e){}d.remove()};
d.appendChild(s);d.appendChild(a);d.appendChild(x);document.body.appendChild(d)})();
