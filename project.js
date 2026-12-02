(() => {
  'use strict';

  const github = 'https://github.com/';
  const validRepo = /^[A-Za-z0-9][A-Za-z0-9-]{0,38}\/[A-Za-z0-9_.-]{1,100}$/;
  const catalogs = new Map();

  const work = new Map();
  const errors = new Map();
  const ui = () => window.UI;
  const personal = () => window.Personal;
  const esc = value => ui().esc(String(value ?? ''));
  const icon = (name, size = 17) => ui().icon(name, size);
  const slugOf = value => {
    if (!validRepo.test(value || '') || String(value).split('/').some(part => part === '.' || part === '..')) return '';
    return String(value).toLowerCase();
  };
  const ghUrl = slug => github + slug.split('/').map(encodeURIComponent).join('/');
  const target = (slug, tab, extra = {}) => ui().go('project', {repo:slug, tab, ...extra});
  const unique = run => String(run.id || run.at || '');
  const modelLabel = run => run.modelCode && run.modelCode !== run.modelName
    ? run.modelName + '（' + run.modelCode + '）' : run.modelName || '模型';
  const encodeDate = value => {
    const date = new Date(value);
    return Number.isFinite(date.valueOf()) ? new Intl.DateTimeFormat('zh-CN', {year:'numeric', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', hour12:false}).format(date) : '日期待确认';
  };

  function source(href, label) {
    return '<a class="source-link" href="' + esc(href) + '" target="_blank" rel="noopener noreferrer">' + esc(label) + '</a>';
  }

  function button(slug, action, label, classes = 'btn', options = '') {
    return '<button type="button" class="' + classes + '" data-action="proj-' + action + '" data-repo="' + esc(slug) + '" ' + options + '>' + label + '</button>';
  }

  function repoData(slug) {
    const data = ui().repo(slug) || {};
    return {...data, slug, description:String(data.description || ''), version:String(data.version || '')};
  }

  function catalog(data) {
    const entry = catalogs.get(data.slug);
    if (!entry || (entry.version && entry.version !== data.version && data.version)) {
      return button(data.slug, 'catalog', '查看仓库中的 Skills');
    }
    if (entry.loading) return '<p role="status">正在读取技能目录…</p>';
    if (entry.error) return '<p role="alert">' + esc(entry.error) + '</p>' + button(data.slug, 'catalog', '重试');
    if (!entry.skills.length && !entry.truncated) return '<p>该提交的目录树中没有 SKILL.md 文件。</p>';
    const rows = entry.skills.map(item => '<li>' + source(item.url, item.name) + ' <small>' + esc(item.path) + '</small></li>').join('');
    return '<p>找到 ' + entry.skills.length + ' 个技能文件' + (entry.truncated ? '，目录仅展示已读取的部分。' : '。') + '</p><ul class="evidence-sources">' + rows + '</ul>';
  }

  function section(title, body) {
    return '<section class="report-section"><h3>' + title + '</h3>' + body + '</section>';
  }

  function article(data,run){
    const sources=(run.sources || []).filter(item=>/^https:\/\//i.test(item.url)).map((item,i)=>'<li>'+source(item.url,'['+(i+1)+'] '+(item.label || item.url))+'</li>');
    return '<article class="report-article"><div class="generated-report">'+esc(run.body)+'</div>'+section('资料来源','<ul class="evidence-sources">'+sources.join('')+'</ul>')+'</article>';
  }
  function generationForm(data, runs, busy) {
    const slug = data.slug;
    const member = personal().currentUser();
    const models = member ? personal().getModels() : [];
    const previous = runs[0];
    const preferred = previous ? previous.modelId : personal().defaultModelId();
    const missing = previous && !models.some(model => String(model.id) === String(preferred));
    const selected = missing ? '' : String(preferred || models[0]?.id || '');
    const error = member ? errors.get(JSON.stringify([member.id, slug])) : null;
    let content;
    if (!member) {
      content = '<p class="muted">登录后，将分析结果保存在自己的记录中。</p>' +
        button(slug, 'start', '登录并分析', 'btn primary');
    } else if (!models.length) {
      content = '<p class="muted">先添加一套个人模型配置，保存后回到这里生成总结。</p>' +
        button(slug, 'configure', '配置我的模型', 'btn primary');
    } else {
      const modelOptions = models.map(model => '<option value="' + esc(model.id) + '"' + (String(model.id) === selected ? ' selected' : '') + '>' + esc(model.name) + (String(model.id) === String(personal().defaultModelId()) ? '（默认）' : '') + '</option>').join('');
      content = '<form data-form="proj-generate" class="model-control stack" data-repo="' + esc(slug) + '"><label class="field">分析模型<select name="model" required' + (busy ? ' disabled' : '') + '>' +
        (missing ? '<option value="" selected disabled>上次的模型已删除，请选择</option>' : '') + modelOptions + '</select></label>' +
        '<button type="submit" class="btn primary"' + (busy ? ' disabled aria-busy="true"' : '') + '>' + icon('sparkles') + (busy ? '正在整理样例…' : previous ? '重新生成总结' : '生成我的总结') + '</button>' +
        (error ? '<small role="alert">' + esc(error) + '</small>' : '') + '</form>';
    }
    return '<section class="report-aside panel stack"><h2 class="section-title">分析设置</h2>' + content + '<small class="muted">使用所选个人模型，成功后保存新版本。</small></section>';
  }

  function overview(data) {
    return '<article class="report-article">' +
      section('关于项目', '<p>' + esc(data.description || '尚未收录项目简介。可在 GitHub 原仓库查看。') + '</p><p>' + source(ghUrl(data.slug), '查看 GitHub 仓库') + '</p>') +
      section('项目资料', '<p>' + (data.language ? '主要语言为 ' + esc(data.language) + '。' : '') + (data.branch ? '默认分支为 ' + esc(data.branch) + '。' : '') + '生成个人总结可查看功能、安装和使用说明。</p>') +
      section('技能目录', catalog(data)) +
      '</article>';
  }

  function history(data, runs) {
    if (!runs.length) return '<section class="empty"><h3>还没有历史总结</h3><p class="muted">每次成功生成的版本都会保存在这里。</p>' + button(data.slug, 'start', '去生成总结', 'btn primary') + '</section>';
    return '<section class="report-article"><h2 class="section-title">历史版本</h2><div class="stack">' + runs.map((run, idx) =>
      '<div class="list-row historical-row"><div><strong>' + esc(run.version || '仓库快照') + '</strong><p class="muted">' + esc(encodeDate(run.at)) + ' / ' + esc(modelLabel(run)) + '</p></div>' +
      button(data.slug, 'read', idx ? '查看此版' : '查看最新版', 'btn', 'data-run="' + esc(unique(run)) + '"') + '</div>'
    ).join('') + '</div></section>';
  }

  function render(params = {}) {
    const slug = slugOf(params.repo || params.slug);
    if (!slug) return '<section class="empty"><h1>项目地址无效</h1><p>请使用包含作者和项目名的 GitHub 仓库地址。</p></section>';
    const data = repoData(slug);
    const tab = ['report','history'].includes(params.tab) ? params.tab : 'overview';
    const member = personal().currentUser();
    const runs = member ? personal().listRuns(slug) : [];
    const idx = params.run ? runs.findIndex(run => unique(run) === params.run) : 0;
    const chosen = runs[Math.max(0,idx)];
    const starred = member && personal().isFav(slug);
    const newVersion = runs.length && data.version && data.version !== runs[0].version;
    const busy = member && work.has(JSON.stringify([member.id,slug]));
    const [owner, name] = slug.split('/');
    const [current, mine, past] = ['仓库概览', '我的总结', '历史版本'];
    const tabs = [['overview',current],['report',mine],['history',past]].map(([key,title]) =>
      button(slug, 'tab', title + (key === 'history' && runs.length ? ' <span>' + runs.length + '</span>' : ''), 'project-tab' + (key === tab ? ' active' : ''), 'data-tab="' + key + '"' + (key === tab ? ' aria-current="page"' : ''))
    ).join('');
    const report = chosen ? '<div class="analysis-paper"><div class="project-meta">' + esc(chosen.version || '仓库资料') + ' / ' + esc(modelLabel(chosen)) + ' / ' + esc(encodeDate(chosen.at)) + '</div>' + article(data,chosen,runs[Math.max(0,idx) + 1]) + '</div>' :
      '<section class="empty"><h2>生成第一份项目总结</h2><p>按你的模型配置保存项目概述、功能和使用说明。</p></section>';
    const reminder = newVersion ? '<div class="project-note update-note"><strong>项目有更新</strong><span>上次总结基于 ' + esc(runs[0].version || '较早快照') + '，当前资料为 ' + esc(data.version) + '。</span></div>' : '';
    return '<div class="project-view">'+(data.loadError?'<div class="project-note">'+esc(data.loadError)+' <button class="btn" data-action="retry-repo">重新获取仓库</button></div>':'')+'<header class="page-head project-heading"><div><p class="repo-owner">'+ esc(owner) + ' /</p><h1 class="page-title">' + esc(name) + '</h1><p class="muted">' + esc(data.description || 'GitHub 公开仓库') + '</p></div><div class="controls project-actions">' +
      button(slug, 'fav', icon('bookmark') + (starred ? '已收藏' : '收藏项目'), 'btn' + (starred ? ' selected' : ''), 'aria-pressed="' + Boolean(starred) + '" data-tab="' + tab + '" data-run="' + esc(params.run || '') + '"') + source(ghUrl(slug), 'GitHub') +
      '</div></header><nav class="project-tabs" aria-label="项目内容">' + tabs + '</nav>' + reminder + '<div class="project-layout"><div>' +
      (tab === 'history' ? history(data, runs) : tab === 'report' ? report : overview(data)) +
      '</div><aside class="project-rail">' + generationForm(data,runs,busy) + '</aside></div></div>';
  }

  function click(action, element) {
    if (!action.startsWith('proj-')) return false;
    const slug = slugOf(element.dataset.repo);
    if (!slug) return true;
    if (action === 'proj-catalog') {
      catalogs.set(slug, {loading:true}); ui().refresh();
      personal().api('catalog?slug=' + encodeURIComponent(slug))
        .then(data => catalogs.set(slug, data))
        .catch(error => catalogs.set(slug, {error:error.message}))
        .finally(() => ui().refresh());
    } else if (action === 'proj-fav') {
      const signedIn = Boolean(personal().currentUser());
      ui().requireLogin(() => { if(signedIn || !personal().isFav(slug))personal().toggleFav(slug); target(slug, element.dataset.tab || 'overview', element.dataset.run ? {run:element.dataset.run} : {}); },{action:'favorite',slug});
    } else if (action === 'proj-read') {
      target(slug, 'report', {run:element.dataset.run});
    } else if (action === 'proj-start') {
      ui().requireLogin(() => {
        if (!personal().getModels().length) ui().go('models', {backRepo:slug, backTab:'report'});
        else target(slug, 'report');
      },{action:'start',slug});
    } else if (action === 'proj-configure') {
      ui().go('models', {backRepo:slug, backTab:'report'});
    } else if (action === 'proj-tab') {
      if (['history','report'].includes(element.dataset.tab) && !personal().currentUser()) {
        ui().requireLogin(() => target(slug,element.dataset.tab),{action:'tab',slug,tab:element.dataset.tab});
      } else {
        target(slug,element.dataset.tab);
      }
    }
    return true;
  }

  function submit(form) {
    if (form.dataset.form !== 'proj-generate') return false;
    const slug = slugOf(form.dataset.repo);
    const member = personal().currentUser();
    if (!slug || !member) return true;
    const fields = new FormData(form);
    const model = personal().getModels().find(entry => String(entry.id) === fields.get('model'));
    if (!model) { ui().toast('请选择可用的模型配置'); return true; }
    const key = JSON.stringify([member.id,slug]);
    if (work.has(key)) return true;
    const origin=location.hash;
    work.set(key,true); errors.delete(key); ui().refresh();
    personal().api("generate",{slug,modelId:model.id}).then(next=>{
      if(personal().currentUser()?.id!==member.id)return;
      personal().accept(next);
      if(location.hash===origin)target(slug,"report");
    }).catch(e=>errors.set(key,e.message)).finally(()=>{work.delete(key);ui().refresh();});
    return true;
  }

  window.Project = {render,click,submit};
})();
