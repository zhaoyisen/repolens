(() => {
  "use strict";

  const providers = {
    OpenAI: ["https://api.openai.com/v1", ""],
    Claude: ["https://api.anthropic.com", ""],
    Gemini: ["https://generativelanguage.googleapis.com", ""],
    DeepSeek: ["https://api.deepseek.com", ""],
    "通义千问": ["https://dashscope.aliyuncs.com/compatible-mode/v1", ""],
    Kimi: ["https://api.moonshot.cn/v1", ""],
    "火山方舟": ["https://ark.cn-beijing.volces.com/api/v3", ""],
    "智谱": ["https://open.bigmodel.cn/api/paas/v4", ""],
    "自定义": ["", ""]
  };

  let lastParams = {};
  const ui = () => window.UI;
  const esc = value => ui().esc(String(value ?? ""));
  const icon = name => ui().icon(name, 18) || "";
  const slugKey = value => String(value || "").toLowerCase();
  const when = at => at ? new Date(at).toLocaleString("zh-CN", {month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"}) : "";
  let state={user:null,models:[],runs:[],favorites:[],defaultId:"",revisions:{}};
  const currentUser=()=>state.user;
  const personalData=()=>state;
  function accept(next){ state=next; }
  async function api(path,data){
    const options=data===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)};
    const response=await fetch("/api/"+path,{...options,cache:"no-store"});
    const result=await response.json();
    if(!response.ok) throw Error(result.error || "请求失败");
    return result;
  }
  async function reload(){accept(await api("state"));}
  async function mutate(path,data){accept(await api(path,data));ui().refresh();}
  function repoInfo(slug) {
    return ui().repo(slug) || {slug};
  }

  const isFav = slug => personalData().favorites.some(item => slugKey(item.slug) === slugKey(slug));
  const getModels = () => personalData().models;
  const defaultModelId = () => personalData().defaultId;
  const listRuns = slug => personalData().runs.filter(run => !slug || slugKey(run.slug) === slugKey(slug));
  const preferredModelId = slug => {
    const previous = listRuns(slug)[0];
    if (!previous) return defaultModelId();
    return getModels().some(model => model.id === previous.modelId) ? previous.modelId : "";
  };

  function needsUpdate(slug, data = personalData()) {
    const run = data.runs.find(item => slugKey(item.slug) === slugKey(slug));
    const favorite = data.favorites.find(item => slugKey(item.slug) === slugKey(slug));
    const last = run?.version || run?.revision || favorite?.version;
    const now = repoInfo(slug).version;
    return Boolean(last && now && now !== last);
  }

  function updateCount() {
    const data = personalData();
    return data.favorites.reduce((count, item) => count + Number(needsUpdate(item.slug, data)), 0);
  }

  function toggleFav(slug){
    if(!currentUser()) return ui().requireLogin(()=>{if(!isFav(slug))toggleFav(slug);},{action:'favorite',slug});
    const enabled=!isFav(slug);
    if(!enabled && !confirm("取消收藏？已生成的历史总结仍可查看。")) return;
    mutate("favorite",{slug,enabled}).catch(e=>ui().toast(e.message));
  }

  function title(label, detail) {
    return '<header class="page-head"><div><h1 class="page-title">' + esc(label) + '</h1>' +
      (detail ? '<p class="muted">' + esc(detail) + '</p>' : '') + '</div></header>';
  }

  function action(code, label, style = "btn", attrs = "") {
    return '<button class="' + style + '" type="button" data-action="' + code + '" ' + attrs + '>' + label + '</button>';
  }

  function empty(mark, heading, detail, buttons) {
    return '<div class="empty personal-empty"><div class="empty-icon">' + icon(mark) + '</div><h2 class="section-title">' + esc(heading) +
      '</h2><p class="muted">' + esc(detail) + '</p><div class="controls">' + buttons + '</div></div>';
  }

  function field(label, control) {
    return '<label class="field"><span>' + esc(label) + '</span>' + control + '</label>';
  }

  function loginView(params) {
    const user = currentUser();
    if (user) {
      const basic = '<dl class="profile-values"><div><dt>账号名</dt><dd>' + esc(user.name) +
        '</dd></div><div><dt>邮箱</dt><dd>' + esc(user.email || "未设置") + '</dd></div><div><dt>微信</dt><dd>' +
        esc(user.wechat ? "已绑定微信" : "未关联") + '</dd></div></dl>';
      const buttons = action("person-models", "管理模型") + (!user.wechat && state.wechatAvailable ? action("person-bind", "绑定微信") : "") +
        action("person-logout", "退出登录");
      const complete = !user.email ? '<form class="panel stack model-editor" data-form="person-complete"><h2 class="section-title">补充账号资料</h2>' +
        field("账号名", '<input name="name" maxlength="32" required autocomplete="off">') +
        field("邮箱", '<input name="email" type="email" required autocomplete="off">') +
        field("密码", '<input name="password" minlength="6" type="password" required autocomplete="new-password" placeholder="至少 6 位">') +
        '<button class="btn primary" type="submit">保存资料</button><p class="muted" role="status" data-feedback></p></form>' : "";
      return title("我的账号") + '<section class="panel stack profile-panel"><h2 class="section-title">个人资料</h2>' +
        basic + '<div class="controls">' + buttons + '</div></section>' + complete;
    }

    const register = params.mode === "register";
    return title(register ? "创建账号" : "登录个人空间", "收藏、分析记录和模型设置随当前账号单独保存。") +
      '<section class="panel stack auth-panel"><nav class="controls" aria-label="登录方式">' +
      action("person-to-login", "账号登录", register ? "btn" : "btn active", !register ? 'aria-current="page"' : "") +
      action("person-to-register", "注册账号", register ? "btn active" : "btn", register ? 'aria-current="page"' : "") + '</nav>' +
      '<form class="stack" data-form="' + (register ? "person-register" : "person-login") + '">' +
      (register ? field("账号名", '<input name="name" required maxlength="32" autocomplete="off" placeholder="账号名">') +
        field("邮箱", '<input name="email" type="email" required autocomplete="off" placeholder="name@example.com">') :
        field("账号名或邮箱", '<input name="login" required autocomplete="off" placeholder="输入账号名或邮箱">')) +
      field("密码", '<input name="password" type="password" required minlength="6" autocomplete="off" placeholder="输入密码">') +
      '<p class="muted" data-feedback role="status"></p><button class="btn primary" type="submit">' +
      (register ? "注册并进入" : "登录") + '</button></form><div class="auth-alt">' +
      (state.wechatAvailable ? action("person-wechat", "微信扫码登录", "btn") : '<small class="muted">本站尚未配置微信扫码登录</small>') + '</div></section>';
  }

  function denied(label) {
    return title(label) + empty("user", "登录后查看", "这个页面只展示当前账号的个人数据。",
      action("person-auth", "登录或注册", "btn primary"));
  }

  function favoritesView() {
    if (!currentUser()) return denied("我的收藏");
    const data = personalData();
    const records = data.favorites.map(fav => ({...fav, updated:needsUpdate(fav.slug, data)}));
    records.sort((a,b) => Number(b.updated) - Number(a.updated));
    if (!records.length) return title("我的收藏") +
      empty("bookmark", "还没有收藏项目", "在排行榜或项目详情点击收藏，之后可以在这里回看。",
      action("person-discover", "去排行榜", "btn primary"));
    const rows = records.map(item => {
      const info = repoInfo(item.slug);
      return '<article class="list-row"><div class="row-body"><button type="button" class="text-link" data-action="person-open" data-slug="' +
        esc(item.slug) + '">' + esc(item.slug) + '</button>' + (item.updated ? ' <span class="pill">项目有更新</span>' : '') +
        '<p class="muted">' + esc(info.description || "公开 GitHub 项目") + '</p></div><div class="controls">' +
        action("person-report", item.updated ? "重新分析" : "查看分析", "btn", 'data-slug="' + esc(item.slug) + '"') +
        action("person-unsave", "取消收藏", "btn", 'data-slug="' + esc(item.slug) + '"') + '</div></article>';
    }).join("");
    return title("我的收藏", "共 " + records.length + " 个项目") + '<section class="panel personal-list">' + rows + '</section>';
  }

  function historyView() {
    if (!currentUser()) return denied("我的分析记录");
    const groups = new Map();
    listRuns().forEach(run => { const key = slugKey(run.slug); if (!groups.has(key)) groups.set(key, []); groups.get(key).push(run); });
    if (!groups.size) return title("我的分析记录") + empty("history", "还没有分析记录",
      "成功生成的总结会按项目归档，每一版都可以回看。", action("person-discover", "去发现项目", "btn primary"));
    let rows = "";
    groups.forEach(runs => {
      const latest = runs[0];
      rows += '<article class="history-item"><div class="list-row"><div class="row-body">' +
        action("person-report", esc(latest.slug), "text-link", 'data-slug="' + esc(latest.slug) + '"') + '<p class="muted">' +
        esc(latest.modelName) + '　' + esc(when(latest.at)) + '</p></div>' +
        (needsUpdate(latest.slug) ? action("person-report", "项目已更新 · 查看总结", "btn", 'data-slug="'+esc(latest.slug)+'"') : '') +
        '<span class="pill">' + runs.length + ' 版总结</span></div>' +
        '<details><summary>历史版本</summary><div class="stack history-versions">' +
        runs.map(run => action("person-run", esc(when(run.at)) + '　' + esc(run.modelName) + (run.version ? '　' + esc(run.version) : ''), "text-link",
          'data-slug="' + esc(run.slug) + '" data-id="' + esc(run.id) + '"')).join("") + '</div></details></article>';
    });
    return title("我的分析记录", groups.size + " 个项目，" + listRuns().length + " 份总结") + '<section class="panel personal-list">' + rows + '</section>';
  }

  function modelEditor(model) {
    const selected = model?.provider || "DeepSeek";
    const fixedDefault = !getModels().length || model?.id === defaultModelId();
    const options = Object.keys(providers).map(name => '<option value="' + esc(name) + '"' + (name === selected ? " selected" : "") +
      '>' + esc(name) + '</option>').join("");
    return '<form class="panel stack model-editor" data-form="person-model" data-id="' + esc(model?.id || "") + '"><h2 class="section-title">' +
      (model ? "编辑模型配置" : "添加模型配置") + '</h2><div class="field-grid">' +
      field("配置名称", '<input name="name" maxlength="48" required value="' + esc(model?.name) + '" placeholder="例如：日常分析">') +
      field("服务商", '<select name="provider" data-model-provider>' + options + '</select>') + '</div>' +
      field("模型地址", '<input name="endpoint" type="url" required value="' + esc(model?.endpoint ?? providers[selected][0]) + '" placeholder="https://">') +
      '<div class="field-grid">' + field("模型名称", '<input name="model" required value="' + esc(model?.model) + '" placeholder="服务商提供的模型 ID">') +
      field("API Key", '<input name="key" type="password" autocomplete="off" placeholder="' + (model ? '留空以保留原密钥' : '输入服务商 API Key') + '" >') + '</div>' +
      '<p class="muted">密钥在服务器加密保存。编辑原配置时，留空可沿用原密钥。</p>' +
      '<label class="check-field"><input name="isDefault" type="checkbox"' + (fixedDefault ? " checked disabled" : "") +
      '> 设为默认模型</label><div class="controls"><button class="btn primary" type="submit">保存配置</button>' +
      action("person-check-model", "测试连接") +
      (getModels().length ? action("person-cancel-model", "取消") : "") +
      '</div><p class="muted" data-feedback role="status"></p></form>';
  }

  function settingsView(params) {
    if (!currentUser()) return denied("模型设置");
    const models = getModels();
    const active = models.find(model => model.id === params.edit);
    const head = title("模型设置", "每次分析都可以切换模型，默认配置用于首次分析。");
    const list = models.map(model => '<article class="list-row"><div class="row-body"><strong>' + esc(model.name) + '</strong> ' +
      (model.id === defaultModelId() ? '<span class="pill">默认模型</span>' : "") + '<p class="muted">' + esc(model.provider) + '　' +
      esc(model.model) + '</p></div><div class="controls">' +
      (model.id !== defaultModelId() ? action("person-default", "设为默认", "btn", 'data-id="' + esc(model.id) + '"') : "") +
      action("person-edit", "编辑", "btn", 'data-id="' + esc(model.id) + '"') +
      action("person-delete", "删除", "btn", 'data-id="' + esc(model.id) + '"') + '</div></article>').join("");
    const adding = !models.length || params.edit === "new" || active;
    return head + (models.length ? '<section class="panel personal-list">' + list + '</section>' : "") +
      (adding ? modelEditor(active) : '<div class="controls">' + action("person-add-model", "添加模型配置", "btn primary") + '</div>');
  }

  function render(view, params = {}) {
    lastParams = {...params};
    if (view === "auth" || view === "account") return loginView(params);
    if (view === "models") return settingsView(params);
    if (view === "favorites") return favoritesView();
    if (view === "history") return historyView();
    return "";
  }

  function feedback(form, message) {
    const region = form.querySelector("[data-feedback]");
    if (region) region.textContent = message;
    else ui().toast(message);
  }

  function modelFields(form){
    return {...Object.fromEntries(new FormData(form)),id:form.dataset.id || "",isDefault:form.elements.isDefault.checked};
  }

  function modelSaved() {
    const repo = lastParams.backRepo || lastParams.returnTo;
    if (repo) ui().go("project", {repo,tab:lastParams.backTab || "report"});
    else ui().go("models");
    ui().toast("模型配置已保存");
  }

  function submit(form) {
    const type = form.dataset.form;
    const path={"person-login":"login","person-register":"register","person-complete":"profile","person-model":"model"}[type];
    if(!path)return false;
    if(!form.reportValidity())return true;
    const data=path==="model"?modelFields(form):Object.fromEntries(new FormData(form));
    const button=form.querySelector('[type="submit"]');
    button.disabled=true;
    api(path,data).then(next=>{
      accept(next);
      if(path==="model")modelSaved();
      else if(path==="profile")ui().refresh();
      else ui().resumeAfterLogin();
    }).catch(e=>feedback(form,e.message)).finally(()=>{button.disabled=false;});
    return true;
  }

  function click(code, el) {
    if (!code?.startsWith("person-")) return false;
    const id = el.dataset.id || "";
    const slug = el.dataset.slug || "";
    switch (code) {
      case "person-auth": ui().requireLogin(() => ui().refresh()); break;
      case "person-models": ui().go("models"); break;
      case "person-to-register": ui().go("auth",{mode:"register"}); break;
      case "person-to-login": ui().go("auth",{mode:"login"}); break;
      case "person-wechat":
      case "person-bind":
        if(!state.wechatAvailable) {ui().toast("微信网站登录尚未配置，请使用账号登录");break;}
        api("wechat/start",{}).then(r=>{location.assign(r.url);}).catch(e=>ui().toast(e.message));break;
      case "person-logout": mutate("logout",{}).then(()=>ui().go("auth")).catch(e=>ui().toast(e.message));break;
      case "person-discover": ui().go("ranking"); break;
      case "person-open": ui().openRepo(slug); break;
      case "person-report": ui().go("project",{repo:slug,tab:"report"}); break;
      case "person-run": ui().go("project",{repo:slug,tab:"report",run:id}); break;
      case "person-unsave": toggleFav(slug); ui().refresh(); break;
      case "person-default": mutate("model/default",{id}).catch(e=>ui().toast(e.message));break;
      case "person-add-model": ui().go("models",{...lastParams,edit:"new"}); break;
      case "person-edit": ui().go("models",{...lastParams,edit:id}); break;
      case "person-cancel-model": { const params = {...lastParams}; delete params.edit; ui().go("models",params); break; }
      case "person-delete":
        if(confirm("删除模型配置？已生成的历史总结仍可查看。"))mutate("model/delete",{id}).catch(e=>ui().toast(e.message));
        break;
      case "person-check-model": {
        const form=el.closest("form");
        if(!form.reportValidity())break;
        el.disabled=true; feedback(form,"正在连接模型…");
        api("model/test",modelFields(form)).then(()=>feedback(form,"已收到该模型的回复。")).catch(e=>feedback(form,e.message)).finally(()=>{el.disabled=false;});
        break;
      }
      default: return false;
    }
    return true;
  }

  document.addEventListener("change", event => {
    if (!event.target.matches("[data-model-provider]")) return;
    const form = event.target.closest("form");
    if (form) form.elements.endpoint.value = providers[event.target.value]?.[0] || "";
  });

  window.Personal = {render,click,submit,currentUser,isFav,toggleFav,getModels,defaultModelId,preferredModelId,listRuns,api,reload,accept,version:slug=>state.revisions?.[slugKey(slug)],needsUpdate,updateCount};
})();
