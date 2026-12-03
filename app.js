(() => {
  'use strict';
  const main = document.querySelector('#main-content');
  const nav = document.querySelector('#main-nav');
  const menu = document.querySelector('#menu-button');
  const account = document.querySelector('#account-button');
  let snapshot;
  const repositoryData=new Map(), pendingRepos=new Set(), repoFailures=new Map();
  let afterLogin, toastTimer, lastView = '';
  const glyphs = {
    menu:'M3 6h18M3 12h18M3 18h18',close:'m6 6 12 12M18 6 6 18',
    link:'M10 13a4.5 4.5 0 0 0 6.6.3l3-3a4.5 4.5 0 0 0-6.4-6.4l-1.7 1.7M14 11a4.5 4.5 0 0 0-6.6-.3l-3 3a4.5 4.5 0 0 0 6.4 6.4l1.7-1.7',
    sparkles:'m12 3 1.9 5.8L20 11l-6.1 2.2L12 19l-2-5.8L4 11l6-2.2ZM19 2v4m-2-2h4',
    bookmark:'M6 5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v16l-6-4-6 4z',
    star:'m12 3 2.7 5.5 6 .9-4.4 4.2 1.1 6-5.4-2.8-5.4 2.8 1.1-6-4.4-4.2 6-.9z',
    clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 6.8v5.5l3.4 2',
    trend:'m3 17 6-6 4 4 8-9m-6 0h6v6',
    rise:'M5 18h3v-6H5zM11 18h3V7h-3zM17 18h3V3h-3z',
    info:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 11v5m0-9v.1',
    user:'M19.5 21v-2a5 5 0 0 0-5-5h-5a5 5 0 0 0-5 5v2M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0Z',
    branch:'M6 7v10m0-1c0-4 11-1 11-8M8.5 4.7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0Zm0 15a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0ZM19.5 5a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0Z',
    book:'M3 5q5-2 9 1v14q-4-3-9-1zM21 5q-5-2-9 1v14q4-3 9-1z',
    chevron:'m9 5 7 7-7 7',left:'m15 5-7 7 7 7',right:'m9 5 7 7-7 7',
    history:'M3 11a9 9 0 1 1 2 7m-2-7V6m0 5h5m4-4v5l3 2',
    settings:'M4 6h16M4 12h16M4 18h16M8 3v6m9 0v6m-8 0v6',
    layers:'m3 8 9-5 9 5-9 5zm0 4 9 5 9-5M3 16l9 5 9-5',
    check:'m4 12 5 5L20 6',folder:'M3 6h6l2 2h10v12H3z',
    grid:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
    external:'M14 4h6v6m0-6-9 9m-2-7H4v14h14v-5'
  };
  function icon(name, size = 18) {
    const path = glyphs[name] || glyphs.layers;
    return '<svg aria-hidden="true" width="'+Number(size)+'" height="'+Number(size)+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="'+path+'"/></svg>';
  }
  function esc(value) {
    return String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  }
  function route() {
    const [path, query = ''] = location.hash.replace(/^#\/?/,'').split('?');
    return {view:path || 'ranking', params:Object.fromEntries(new URLSearchParams(query))};
  }
  function url(view, params = {}) {
    const q = new URLSearchParams(Object.entries(params).filter(([,v]) => v != null && v !== '')).toString();
    return '#/'+view+(q?'?'+q:'');
  }
  function go(view, params = {}) {
    const target = url(view, params);
    if (target === location.hash) render();
    else location.hash = target;
  }
  function repo(slug) {
    const key = String(slug || '').toLowerCase();
    const info=repositoryData.get(key), row=snapshot?.items?.find(item=>item.slug.toLowerCase()===key);
    return {...row,...info,slug:info?.slug || row?.slug || slug,version:Personal.version(key) || info?.version || '',loadError:repoFailures.get(key)};
  }
  function loadRepo(slug){
    const key=String(slug || '').toLowerCase();
    if(!cleanSlug(key) || Date.now()-(repositoryData.get(key)?.loadedAt || 0)<300000 || repoFailures.has(key) || pendingRepos.has(key))return;
    pendingRepos.add(key);
    Personal.api('repo?slug='+encodeURIComponent(key)).then(async data=>{
      repositoryData.set(key,{...data,loadedAt:Date.now()});
      if(Personal.version(key) && Personal.version(key)!==data.version)await Personal.reload();
    })
      .catch(e=>repoFailures.set(key,e.message)).finally(()=>{pendingRepos.delete(key);if(route().view==='project')render();});
  }
  function openRepo(slug) { go('project',{repo:repo(slug).slug}); }
  function requireLogin(callback, intent) {
    if (Personal.currentUser()) { callback(); return; }
    const origin = location.hash || '#/ranking';
    sessionStorage.setItem('repolens-return',origin);
    if(intent)sessionStorage.setItem('repolens-intent',JSON.stringify(intent));
    else sessionStorage.removeItem('repolens-intent');
    afterLogin = {origin, callback};
    go('auth');
  }
  function resumeAfterLogin() {
    const pending = afterLogin; afterLogin = undefined;
    const back=sessionStorage.getItem('repolens-return');
    let intent;
    try{intent=JSON.parse(sessionStorage.getItem('repolens-intent'));}catch{}
    sessionStorage.removeItem('repolens-return');sessionStorage.removeItem('repolens-intent');
    if (pending) {
      history.replaceState(null,'',pending.origin);
      render(); pending.callback(); render();
    } else {
      history.replaceState(null,'',back?.startsWith('#/')?back:'#/ranking');
      const slug=typeof intent?.slug==='string' && cleanSlug(intent.slug);
      if(slug && intent.action==='favorite' && !Personal.isFav(slug))Personal.toggleFav(slug);
      if(slug && intent.action==='start') {
        if(Personal.getModels().length)go('project',{repo:slug,tab:'report'});
        else go('models',{backRepo:slug,backTab:'report'});
      }
      if(slug && intent.action==='tab' && ['history','report'].includes(intent.tab))go('project',{repo:slug,tab:intent.tab});
      render();
    }
  }
  function toast(message) {
    const box = document.querySelector('#toast');
    box.textContent = message; box.classList.add('visible');
    clearTimeout(toastTimer); toastTimer = setTimeout(()=>box.classList.remove('visible'),2800);
  }
  window.UI = {go,refresh:()=>render(),icon,esc,toast,repo,requireLogin,resumeAfterLogin,openRepo};
  const nf = new Intl.NumberFormat('en-US');
  const snapshotFormat = new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'long',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});
  const perPage = 5;
  function hero() {
    return '<section class="hero" aria-label="公开仓库分析"><div class="hero-inner">'+
      '<h1 class="hero-word" aria-label="RepoLens"><span>Repo</span><span class="word-mark">'+icon('branch',50)+'</span><span>Lens</span></h1>'+
      '<p class="hero-desc">发现正在走红的开源项目，用 AI 读懂它的功能与用法。</p>'+
      '<form class="repo-search" data-form="discover" novalidate>'+icon('link',22)+'<label class="visually-hidden" for="repo-url">GitHub 仓库地址</label><input id="repo-url" name="repo" aria-describedby="search-feedback" inputmode="url" placeholder="粘贴 GitHub 仓库地址" autocomplete="off" spellcheck="false" required><button class="btn primary" type="submit">'+icon('sparkles',16)+'分析项目</button></form>'+
      '<p id="search-feedback" class="search-feedback" role="status"></p>'+
      '<div class="examples"><span>试一试</span>'+[['obra/superpowers','Superpowers'],['google-labs-code/stitch-skills','Stitch Skills'],['obsidianmd/obsidian-skills','Obsidian Skills']].map(([slug,name])=>'<a href="'+url('project',{repo:slug})+'">'+esc(name)+'</a>').join('')+'</div></div></section>';
  }
  function rowMarkup(item,i) {
    const [owner,name] = item.slug.split('/');
    const fav=Personal.isFav(item.slug);
    const link=url('project',{repo:item.slug});
    return '<tr><td class="order">'+String(i+1).padStart(2,'0')+'</td><td class="repo-cell">'+
      '<a class="repo-name" href="'+link+'"><span class="avatar" data-label="'+esc(owner.slice(0,2).toUpperCase())+'"><img src="'+esc(item.avatar)+'" width="38" height="38" alt="" loading="lazy"></span><span class="repo-label"><span class="row-title"><span class="owner">'+esc(owner)+' / </span><strong>'+esc(name)+'</strong></span><span class="row-desc">'+esc(item.description)+'</span></span></a></td>'+
      '<td class="lang"><span class="lang-tag">'+esc(item.language || '未标注')+'</span></td><td class="stars num">'+nf.format(item.stars)+'</td><td class="gain num">'+(Number.isFinite(item.week)?(item.week>0?'+':'')+nf.format(item.week):'—')+'</td><td class="save-cell"><button class="icon-btn bookmark'+(fav?' saved':'')+'" type="button" aria-label="'+(fav?'取消收藏 ':'收藏 ')+esc(item.slug)+'" aria-pressed="'+fav+'" data-action="fav" data-repo="'+esc(item.slug)+'">'+icon('bookmark',18)+'</button></td></tr>';
  }
  function ranking(params) {
    const isGrowth=params.list==='growth';
    const list=(isGrowth?snapshot?.growthItems:snapshot?.items) || [];
    const pages=Math.max(1,Math.ceil(list.length/perPage));
    const page=Math.min(pages,Math.max(1,parseInt(params.page,10)||1));
    const pageNumbers=Array.from(new Set([1,page-1,page,page+1,pages])).filter(n=>n>0 && n<=pages).sort((a,b)=>a-b);
    const linkFor = n => url('ranking',{...(isGrowth?{list:'growth'}:{}),...(n>1?{page:n}:{})});
    const tabs=[['hot','热门榜','trend'],['growth','升星榜','rise']].map(([key,name,symbol])=>{
      const selected=(isGrowth?'growth':'hot')===key;
      return '<a class="rank-tab'+(selected?' active':'')+'" '+(selected?'aria-current="page"':'')+' href="'+url('ranking',key==='hot'?{}:{list:'growth'})+'">'+icon(symbol,16)+name+'</a>';
    }).join('');
    const table = list.length ? '<div class="table-wrap"><table><thead><tr><th scope="col" class="order">排名</th><th scope="col">项目</th><th scope="col" class="lang">语言</th><th scope="col" class="stars num">总星数</th><th scope="col" class="gain num">7 天净增</th><th scope="col" class="save-cell"><span class="visually-hidden">收藏</span></th></tr></thead><tbody>'+list.slice((page-1)*perPage,page*perPage).map((item,i)=>rowMarkup(item,(page-1)*perPage+i)).join('')+'</tbody></table></div>'+
      '<div class="list-footer"><span>显示 '+((page-1)*perPage+1)+'–'+Math.min(page*perPage,list.length)+' 项，共 '+list.length+' 项</span><div class="pager" aria-label="榜单分页">'+pageNumbers.map((n,i)=>(i && n>pageNumbers[i-1]+1?'<span aria-hidden="true">…</span>':'')+'<a href="'+linkFor(n)+'" '+(page===n?'class="current" aria-current="page"':'')+' aria-label="第 '+n+' 页">'+n+'</a>').join('')+'</div></div>' :
      '<div class="empty"><h3>'+(isGrowth?'正在积累净增数据':'正在获取公开榜单')+'</h3><p>请刷新页面，或查看 GitHub 官方周榜。</p><a href="https://github.com/trending?since=weekly">查看数据来源</a></div>';
    const stampLabel={bootstrap:'历史快照',cached:'最近成功采集',partial:'部分来源已更新',live:'更新'};
    const captureTime=snapshot?.captured ? snapshotFormat.format(new Date(snapshot.captured))+' · '+(stampLabel[snapshot.status] || '采集') : '等待首次采集';
    return hero()+'<section class="leaderboard content-width" aria-labelledby="rank-heading"><div class="rank-title"><div class="rank-heading-group"><h2 id="rank-heading">已发现项目榜</h2><span class="period">近 7 天</span></div><span class="snapshot-time">'+icon('clock',15)+'<time datetime="'+esc(snapshot?.captured)+'">'+esc(captureTime)+'</time></span></div>'+
    '<div class="rank-controls"><div class="rank-tabs" aria-label="榜单切换">'+tabs+'</div><details class="rank-method"><summary>'+icon('info',15)+'榜单说明</summary><div>'+esc(snapshot?.note || '每小时采集公开项目快照。')+'</div></details></div>'+
    '<p class="scope-note">覆盖 '+(snapshot?.candidateCount ?? '—')+' 个候选项目，'+(snapshot?.measuredCount ?? '—')+' 个具备七天净增数据。</p>'+(isGrowth?'<p class="scope-note">仅统计有可核实基线的公开项目；首次启动后持续积累数据。</p>':'')+table+'</section>';
  }
  function cleanSlug(raw) {
    const value=raw.trim();
    let path=value;
    if (/^https?:\/\//i.test(value) || /^github\.com\//i.test(value)) {
      try {
        const parsed=new URL(/^github\.com\//i.test(value)?'https://'+value:value);
        if (parsed.hostname.toLowerCase()!=='github.com' || parsed.username || parsed.password || parsed.port) return null;
        path=parsed.pathname.replace(/^\//,'');
      } catch {return null;}
    }
    path=path.replace(/\/$/,'').replace(/\.git$/i,'');
    return /^[a-z0-9][a-z0-9-]*\/[a-z0-9_.-]+$/i.test(path) && !path.split('/').some(p=>p==='.'||p==='..')?path:null;
  }
  function render() {
    const {view,params}=route();
    const titles={notifications:'通知中心',ranking:'发现',auth:'账号',project:'项目详情',favorites:'我的收藏',history:'分析记录',models:'模型设置'};
    const active=Object.hasOwn(titles,view)?view:'ranking';
    if(active==='project')loadRepo(params.repo || params.slug);
    const user=Personal.currentUser();
    document.title=titles[active]+' | 开源透镜 · RepoLens';
    account.innerHTML=(user?icon('user',15):'')+esc(user?.name||'登录 / 注册');
    account.setAttribute('aria-label',user?'管理我的账号':'登录或注册');
    nav.querySelectorAll('.nav-link').forEach(a=> {
      const current=a.dataset.view===(active==='project'?'ranking':active);
      if(current)a.setAttribute('aria-current','page'); else a.removeAttribute('aria-current');
      if(a.dataset.view==='favorites'){
        const n=Personal.updateCount();
        a.innerHTML='我的收藏'+(n?' <span class="nav-count" aria-label="'+n+' 个项目有更新">'+n+'</span>':'');
      }
    });
    menu.setAttribute('aria-expanded','false');nav.classList.remove('open');
    main.innerHTML=active==='ranking'?ranking(params):'<div class="inner-page content-width"><a class="breadcrumb" href="#/ranking">发现</a><span class="bread-slash">/</span><span class="breadcrumb-current">'+esc(titles[active])+'</span>'+(active==='project'?Project.render(params):Personal.render(active,params))+'</div>';
    if(lastView!==active && lastView) window.scrollTo(0,0);
    lastView=active;
  }
  document.addEventListener('click',event=>{
    const el=event.target.closest('[data-action]');if(!el)return;
    const action=el.dataset.action;
    if(action==='retry-repo'){repoFailures.delete(String(route().params.repo || '').toLowerCase());render();return;}
    if(action==='menu'){const open=nav.classList.toggle('open');menu.setAttribute('aria-expanded',String(open));return;}
    if(action==='account'){go('auth');return;}
    if(action==='fav'){Personal.toggleFav(el.dataset.repo);render();return;}
    if(Personal.click(action,el))return;
    Project.click(action,el);
  });
  document.addEventListener('submit',event=>{
    const form=event.target;
    if(!form.matches('[data-form]'))return;
    event.preventDefault();
    if(form.dataset.form==='discover'){
      const input=form.elements.repo, slug=cleanSlug(input.value);
      if(slug){openRepo(slug);return;}
      input.setAttribute('aria-invalid','true');
      document.querySelector('#search-feedback').textContent='请输入 GitHub 仓库主页地址，例如 github.com/obra/superpowers。';
      input.focus();return;
    }
    if(!Personal.submit(form))Project.submit(form);
  });
  document.addEventListener('error',event=>{if(event.target.matches?.('.avatar img')){const box=event.target.parentElement;box.textContent=box.dataset.label;}},true);
  document.addEventListener('keydown',event=>{if(event.key==='Escape'){nav.classList.remove('open');menu.setAttribute('aria-expanded','false');document.querySelector('.rank-method[open]')?.removeAttribute('open');}});
  menu.innerHTML=icon('menu',20);
  window.addEventListener('hashchange',render);
  async function refreshPublic(){
    try {snapshot=await Personal.api('ranking');} catch {toast('排行榜暂不可用');}
    if(route().view==='ranking')render();
  }
  async function start(){
    try {await Personal.reload();} catch {
      main.innerHTML='<div class="content-width empty"><h1>无法连接 RepoLens 服务</h1><p>请从运行中的网站地址打开，或刷新重试。</p></div>';
      return;
    }
    if(Personal.currentUser() && route().view==='auth' && route().params.oauth==='1'){
      resumeAfterLogin();
    }
    render(); Activity.poll(); await refreshPublic();
    setInterval(async()=>{
      if(document.hidden)return;
      await refreshPublic();
      if(Personal.currentUser())try{await Personal.reload();if(['favorites','history','project'].includes(route().view))render();}catch{}
    },300000);
  }
  start();
})();
