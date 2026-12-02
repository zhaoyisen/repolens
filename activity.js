(() => {
  "use strict";
  const pages = new Map();
  const statusNames = {queued:"排队中", running:"分析中", succeeded:"已完成", failed:"失败"};
  let owner, unread = 0, recent = [], latestNotice, polling = false;
  const esc = value => UI.esc(value ?? "");
  const url = (view,params) => "#/"+view+"?"+new URLSearchParams(params);
  const current = () => Personal.currentUser()?.id || "";
  function reset(id) {
    if (owner === id) return;
    owner=id; pages.clear(); unread=0; recent=[]; latestNotice=undefined;
    bell();
  }
  function bell() {
    const button=document.querySelector("#notice-button");
    button.hidden=!owner;
    button.querySelector("span").textContent=unread || "";
    button.setAttribute("aria-label","通知中心，"+unread+" 条未读");
  }
  function read(path) {
    if (!owner) return null;
    if (!pages.has(path)) {
      const entry = {loading:true};
      pages.set(path,entry);
      Personal.api(path).then(value=>{entry.value=value;})
        .catch(error=>{entry.error=error.message;})
        .finally(()=>{entry.loading=false;if(pages.get(path)===entry)UI.refresh();});
    }
    return pages.get(path);
  }
  function fallback(entry) {
    return entry?.error ? '<p role="alert">'+esc(entry.error)+' <button class="btn" data-activity="retry">重试</button></p>' : '<p role="status">正在读取…</p>';
  }
  function report(slug, id, draw) {
    const entry=read("report?id="+encodeURIComponent(id));
    if(entry?.value && entry.value.slug.toLowerCase()!==slug.toLowerCase())return "<p>该报告不属于当前项目。</p>";
    return entry?.value ? draw(entry.value) : fallback(entry);
  }
  function pager(view,params,page,total) {
    return '<div class="pager">'+(page>1?'<a href="'+esc(url(view,{...params,page:page-1}))+'">上一页</a>':'')+
      (total>20?'<span>第 '+page+' 页，共 '+Math.ceil(total/20)+' 页</span>':'')+
      (page*20<total?'<a href="'+esc(url(view,{...params,page:page+1}))+'">下一页</a>':'')+'</div>';
  }
  function jobLine(job) {
    const href=url("project",{repo:job.slug, tab:"report", ...(job.runId?{run:job.runId}:{job:job.id})});
    return '<article class="list-row"><div><a href="'+esc(href)+'">'+esc(job.slug)+'</a><p>'+esc(job.modelName)+' · '+esc(statusNames[job.status])+'</p>'+
      (job.error?'<small>'+esc(job.error)+'</small>':'')+'</div></article>';
  }
  function history(params,slug="") {
    const tasks=params.list==="jobs" && !slug;
    const page=Math.max(1,parseInt(params.page,10)||1);
    const path=(tasks?"jobs":"history")+"?page="+page+(slug?"&slug="+encodeURIComponent(slug):"");
    const entry=read(path);
    const header=slug?"":'<h1>我的分析记录</h1><div class="controls"><a class="btn" href="#/history">历史总结</a><a class="btn" href="#/history?list=jobs">分析任务</a></div>';
    if(!entry?.value)return header+fallback(entry);
    const {items,total}=entry.value;
    const rows=items.map(item=>tasks?jobLine(item):'<article class="list-row history-item"><div><a class="text-link" href="'+esc(url("project",{repo:item.slug,tab:"report",run:item.id}))+'">'+esc(item.slug)+'</a><p>'+esc(item.modelName)+' · '+esc(item.version.slice(0,10))+' · '+esc(new Date(item.at).toLocaleString())+'</p></div></article>').join("");
    return header+'<section class="panel">'+(rows || '<p class="personal-empty">暂无'+(tasks?'分析任务':'历史总结')+'</p>')+'</section>'+pager(slug?"project":"history",params,page,total);
  }
  function notices(params) {
    const page=Math.max(1,parseInt(params.page,10)||1);
    const entry=read("notifications?page="+page);
    const header='<div class="page-head"><h1>通知中心</h1><button class="btn" data-activity="all">全部标为已读</button></div>';
    if(!entry?.value)return header+fallback(entry);
    const {items,total}=entry.value;
    return header+'<section class="panel">'+(items.map(n=>'<article class="list-row"><div><button class="text-link" data-activity="open" data-id="'+esc(n.id)+'">'+(n.read?'':'● ')+esc(n.message || n.slug)+'</button><p>'+esc(n.slug)+' · '+esc(new Date(n.createdAt).toLocaleString())+'</p></div></article>').join("") || '<p>暂无通知</p>')+'</section>'+pager("notifications",{},page,total);
  }
  function projectJob(slug,id) {
    const job=id ? read("job?id="+encodeURIComponent(id))?.value : recent.find(j=>j.slug.toLowerCase()===slug.toLowerCase());
    if(!job || job.slug.toLowerCase()!==slug.toLowerCase())return null;
    return job;
  }
  function jobNote(job) {
    return job ? '<div class="project-note" role="status">'+esc(statusNames[job.status])+' · '+esc(job.error || job.modelName)+
      (job.status==="running" || job.status==="queued"?'，离开页面后会继续，完成后将发送站内通知。':'')+'</div>':'';
  }
  function clearLists() {
    for(const k of pages.keys())if(!k.startsWith("report?"))pages.delete(k);
  }
  async function poll() {
    if (!current() || polling || document.hidden) return;
    const uid=current(); polling=true;
    try {
      const data=await Personal.api("activity");
      if(current()!==uid)return;
      const id=data.latest[0]?.id || "";
      const changed=JSON.stringify(recent)!==JSON.stringify(data.jobs) || latestNotice!==id || unread!==data.unread;
      if(latestNotice!==undefined && id && latestNotice!==id) UI.toast(data.latest[0].message || "收到新通知");
      latestNotice=id;recent=data.jobs;unread=data.unread;bell();
      if(changed) {
        clearLists();await Personal.reload();
        if(current()===uid && /^#\/(history|project|notifications|favorites)/.test(location.hash))UI.refresh();
      }
    } catch {} finally {polling=false;}
  }
  document.addEventListener("click",async event=>{
    const el=event.target.closest("[data-activity]");if(!el)return;
    const uid=current();
    try {
      if(el.dataset.activity==="retry"){pages.clear();UI.refresh();return;}
      if(el.dataset.activity==="all")await Personal.api("notifications/read",{all:true});
      else {
        const note=Array.from(pages.values()).flatMap(x=>x.value?.items || []).find(n=>n.kind && String(n.id)===el.dataset.id);
        if(!note)return;
        await Personal.api("notifications/read",{id:note.id});
        if(current()!==uid)return;
        UI.go("project",{repo:note.slug,tab:"report",run:note.runId || "",job:note.jobId || "",from:note.fromVersion || "",to:note.version || ""});
      }
      clearLists();await poll();UI.refresh();
    } catch(e){UI.toast(e.message);}
  });
  function submitted(job) {
    recent=[job,...recent.filter(j=>j.id!==job.id)];clearLists();
  }
  function projectRuns(slug) {return read("history?page=1&slug="+encodeURIComponent(slug));}
  window.Activity={reset,poll,report,history,notices,projectJob,jobNote,submitted,projectRuns,fallback};
  setInterval(poll,5000);
  document.addEventListener("visibilitychange",()=>{if(!document.hidden)poll();});
})();
