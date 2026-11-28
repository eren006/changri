// 圣诞主题：卡片顶上的积雪（每处厚薄不同：整片 / 几块 / 几片雪粒）+ 悬停落雪粉。跟主页 packaging/site/guide.html.in 同一套画法。
// 后台和小手机各放一份（两边的 static 分开），两份必须一样，tests/test_xmas_theme.py 会核对。
(function(){
  var calm=matchMedia("(prefers-reduced-motion: reduce)").matches,hover=matchMedia("(hover: hover)").matches,uid=0;
  var COLS=["#ffffff","#fff1bf","#cfeeff","#ffd9ec","#e4dbff"];
  function rng(s){return function(){s=(s*9301+49297)%233280;return s/233280}}
  function f(n){return n.toFixed(1)}
  function mid(a,b){return f((a[0]+b[0])/2)+","+f((a[1]+b[1])/2)}
  function smooth(p){var d="M"+mid(p[p.length-1],p[0]);for(var i=0;i<p.length;i++)d+="Q"+f(p[i][0])+","+f(p[i][1])+" "+mid(p[i],p[(i+1)%p.length]);return d+"Z"}
  function pick(r,w){var x=r(),acc=0;for(var key in w){acc+=w[key];if(x<acc)return key}return key}
  function sparkles(r,n,xy,k,tw){var g="";for(var i=0;i<n;i++){var p=xy(),t=r()<tw;
    g+='<circle cx="'+f(p[0])+'" cy="'+f(p[1])+'" r="'+((.35+r()*.75)*k).toFixed(2)+'" fill="'+COLS[Math.floor(r()*COLS.length)]+'"'+(t?' class="gl" style="animation-delay:-'+(r()*3).toFixed(2)+'s"':' opacity=".8"')+'/>'}return g}
  function star(r,x,y,s){var c=f(x)+" "+f(y);
    return '<path class="gl star" style="animation-delay:-'+(r()*4).toFixed(2)+'s" fill="#fff" d="M'+f(x)+" "+f(y-s)+"Q"+c+" "+f(x+s)+" "+f(y)+"Q"+c+" "+f(x)+" "+f(y+s)+"Q"+c+" "+f(x-s)+" "+f(y)+"Q"+c+" "+f(x)+" "+f(y-s)+'Z"/>'}
  // 雪堆：底色是偏蓝的阴影，上面叠一层往上挪一点的白，露出下沿的蓝灰边；再盖一层雪粒噪点
  function pile(id,d,W,H,k,seed,extra){
    return '<svg width="'+W+'" height="'+H+'" viewBox="0 0 '+W+" "+H+'"><defs>'+
      '<linearGradient id="'+id+'g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff"/><stop offset=".5" stop-color="#f8fafb"/><stop offset="1" stop-color="#e3ebf0"/></linearGradient>'+
      '<clipPath id="'+id+'c"><path d="'+d+'"/></clipPath>'+
      '<filter id="'+id+'f" x="0" y="0" width="100%" height="100%"><feTurbulence type="fractalNoise" baseFrequency="1.2" numOctaves="2" seed="'+seed+'"/><feColorMatrix values="0 0 0 0 .5  0 0 0 0 .58  0 0 0 0 .68  0 0 0 -1.8 1"/></filter>'+
      '</defs><path d="'+d+'" fill="#b9c8d4"/><g clip-path="url(#'+id+'c)">'+
      '<path d="'+d+'" fill="url(#'+id+'g)" transform="translate(0 '+(-2.4*k).toFixed(2)+')"/>'+
      '<rect width="'+W+'" height="'+H+'" filter="url(#'+id+'f)" opacity=".4"/>'+extra+'</g></svg>'}
  function flakes(r,n,xy,k){var g="";for(var i=0;i<n;i++){var p=xy();
    g+='<ellipse cx="'+f(p[0])+'" cy="'+f(p[1])+'" rx="'+f((1+r()*1.3)*k)+'" ry="'+f((.7+r()*.8)*k)+'" fill="#fbfdfe" stroke="#c3d1db" stroke-width=".4"/>'}return g}

  function buildCard(cap){
    var W=Math.round(cap.clientWidth),H=cap.clientHeight;if(W<40||!H||(cap._w===W&&cap._h===H))return;
    cap._w=W;cap._h=H;
    var k=H/26,r=rng(cap._seed),id="sn"+(++uid),drips=[],kind=cap._kind,i,x,d="",lumps=[];
    if(kind==="dust"){
      var dz=function(){return [6+r()*(W-12),(9.4+r()*2.6)*k]};
      cap.innerHTML='<svg width="'+W+'" height="'+H+'" viewBox="0 0 '+W+" "+H+'">'+flakes(r,Math.max(4,Math.round(W/26)),dz,Math.max(k,.85))+sparkles(r,Math.round(W/16),dz,Math.max(k,.85),.4)+(r()<.6?star(r,10+r()*(W-20),9*k,(2.2+r()*1.4)*Math.max(k,.85)):"")+'</svg>';
      cap._drips=[20+r()*60];return;
    }
    if(kind==="full")lumps.push([0,W]);
    else{var m=2+Math.floor(r()*3),seg=W/m;for(i=0;i<m;i++){var w=Math.min(seg-8,(.32+r()*.5)*seg+16),x0=i*seg+r()*(seg-w);lumps.push([x0,x0+w])}}
    lumps.forEach(function(L){
      var x0=L[0],x1=L[1],w=x1-x0,top=[[x0,10.5*k]],bot=[],dx=[],step=15,big=kind==="full";
      var nd=big?Math.max(1,Math.round(w/170)):(w>55&&r()<.55?1:0);
      for(i=0;i<nd;i++)dx.push(x0+(i+.2+r()*.6)*w/nd);
      // 高低起伏 = 两道缓坡叠加（大雪丘）+ 小雪包；两端 22px 内慢慢变薄
      var p1=r()*6.3,p2=r()*6.3,f1=1.2+r()*1.6,f2=2.6+r()*2.4;
      x=x0;while(true){x+=big?9+r()*16:6+r()*11;if(x>x1-(big?8:6))break;
        var u=(x-x0)/w,e=big?Math.min(1,(x-x0)/22,(x1-x)/22):Math.pow(Math.sin(Math.PI*u),.55),
            mound=big?.5+.32*Math.sin(u*f1*6.28+p1)+.18*Math.sin(u*f2*6.28+p2):1;
        top.push([x,(10.5-e*((big?1.8:2.6)+mound*(big?7.2:6.4)+r()*(big?1.8:1.4)))*k])}
      top.push([x1,10.5*k]);
      for(x=x1-step*.5;x>x0+4;x-=step){var y=(11.6+r()*1.6)*k;
        dx.forEach(function(q){var t=Math.abs(x-q);if(t<step*.55){y=(18.5+r()*5)*k;drips.push(x/W*100)}else if(t<step*1.5)y=Math.max(y,(13.6+r()*1.8)*k)});
        bot.push([x,y])}
      if(!bot.length)bot.push([(x0+x1)/2,12.2*k]);
      d+=smooth(top.concat(bot));
    });
    var g=sparkles(r,Math.round(W/(kind==="full"?6:9)),function(){var L=lumps[Math.floor(r()*lumps.length)];return [L[0]+r()*(L[1]-L[0]),(2.5+r()*10)*k]},Math.max(k,.8),.38);
    var ns=kind==="full"?Math.max(2,Math.round(W/140)):Math.min(lumps.length,1+Math.floor(r()*2));
    for(i=0;i<ns;i++){var L=lumps[i%lumps.length];g+=star(r,L[0]+(.2+r()*.6)*(L[1]-L[0]),(3.5+r()*5)*k,(2.4+r()*1.8)*Math.max(k,.8))}
    cap._drips=drips.length?drips:[(lumps[0][0]+lumps[0][1])/2/W*100];
    cap.innerHTML=pile(id,d,W,H,k,cap._seed,g);
  }

  function dust(cap){
    if(calm||cap._busy||!cap._drips)return;cap._busy=true;setTimeout(function(){cap._busy=false},900);
    for(var k=0;k<3;k++){
      var dot=document.createElement("i"),z=(2+Math.random()*1.6).toFixed(1)+"px";dot.className="snowdust";
      dot.style.left=(cap._drips[k%cap._drips.length]+(Math.random()*4-2))+"%";
      dot.style.top=Math.round(cap.clientHeight*.62)+"px";
      dot.style.background=COLS[Math.floor(Math.random()*COLS.length)];
      dot.style.setProperty("--dx",(Math.random()*10-5).toFixed(1)+"px");
      dot.style.setProperty("--fd",(1.1+Math.random()*.6).toFixed(2)+"s");
      dot.style.animationDelay=(k*.12).toFixed(2)+"s";dot.style.width=dot.style.height=z;
      dot.addEventListener("animationend",function(){this.remove()});
      cap.appendChild(dot);
    }
  }
  function build(cap){buildCard(cap)}
  var ro=window.ResizeObserver?new ResizeObserver(function(es){es.forEach(function(e){var c=e.target._snow||e.target;if(c.isConnected)build(c)})}):null;
  var n=0;
  function add(el,kind){
    var cap=document.createElement("span");cap.className="snowcap";cap.setAttribute("aria-hidden","true");
    cap._seed=17+n*37;cap._kind=kind;cap.style.setProperty("--sd",((n%12)*.08).toFixed(2)+"s");
    el.insertBefore(cap,el.firstChild);el._snow=cap;build(cap);
    if(ro)ro.observe(cap);
    if(hover)el.addEventListener("mouseenter",function(){dust(cap)});
  }
  // 哪些元素积雪由页面给：<script data-snow="选择器">。每个元素只抽一次签，重渲染时不会变来变去；超过 60 处就不加了，长列表不卡
  var SEL=(document.currentScript&&document.currentScript.dataset.snow)||"";
  if(!SEL)return;
  function scan(root){
    root.querySelectorAll(SEL).forEach(function(el){
      if(el._snowDone||n>=60||el.offsetWidth<90)return;el._snowDone=true;
      var r=rng(31+(n++)*53);r();
      var kind=pick(r,{none:.12,dust:.2,patch:.3,full:.38});if(kind!=="none")add(el,kind);
    });
  }
  scan(document.body);
  var pend=false;
  new MutationObserver(function(ms){if(pend)return;pend=true;requestAnimationFrame(function(){pend=false;scan(document.body)})}).observe(document.body,{childList:true,subtree:true});
})();
