// Launched by check-service-ui.py against a fresh private store.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const bundled = path.join(process.env.USERPROFILE || "", ".cache", "codex-runtimes", "codex-primary-runtime",
  "dependencies", "node", "node_modules", "playwright");
const {chromium} = require(process.env.PLAYWRIGHT_PATH || (fs.existsSync(bundled) ? bundled : "playwright"));
const edge = process.env.CHROME_PATH || (process.platform==="win32" ? path.join(process.env["ProgramFiles(x86)"], "Microsoft", "Edge", "Application", "msedge.exe") : undefined);

async function main() {
  const origin = process.argv[2];
  const browser = await chromium.launch({executablePath:edge, headless:true});
  try {
    const context = await browser.newContext({locale:"zh-CN", viewport:{width:1366,height:850}});
    const errors = [];
    context.on("page", tab=>tab.on("pageerror",e=>errors.push(e.message)));
    await context.route("**/*", route => new URL(route.request().url()).origin === origin ?
      route.continue() : route.abort());
    context.setDefaultTimeout(10000);
    let page = await context.newPage();
    const action = name => page.locator('[data-action="' + name + '"]');
    const nav = name => page.locator('#main-nav [data-view="' + name + '"]').click();
    const form = name => page.locator('form[data-form="' + name + '"]');
    async function send(name, data, api) {
      const target = form(name);
      for (const [field, value] of Object.entries(data)) {
        await target.locator('[name="' + field + '"]').fill(value);
      }
      const [res] = await Promise.all([
        page.waitForResponse(r => r.url() === origin + "/api/" + api && r.request().method() === "POST"),
        target.locator('[type="submit"]').click(),
      ]);
      assert.equal(res.status(), api === "generate" ? 202 : 200, api + " request failed");
    }
    const password = "temporary-browser-test";
    async function register(name) {
      await action("person-to-register").click();
      await send("person-register", {name, email:name + "@example.org", password}, "register");
    }
    async function logout() {
      await action("account").click();
      await action("person-logout").click();
      await form("person-login").waitFor();
    }
    await page.goto(origin);
    await page.locator("table tbody tr").first().waitFor();
    const rankingCount = await page.locator("table tbody tr").count();
    await page.locator("#repo-url").fill("https://github.com/acme/atlas");
    await form("discover").locator('[type="submit"]').click();
    await page.getByText("Map tool", {exact:true}).first().waitFor();
    await action("proj-catalog").click();
    await page.getByRole("link",{name:"draw",exact:true}).waitFor();
    await action("proj-fav").click();
    await register("AtlasReader");
    await page.locator('[data-action="proj-fav"][aria-pressed="true"]').waitFor();
    await action("proj-configure").click();
    await form("person-model").locator('[name="provider"]').selectOption("OpenAI");
    await send("person-model", {name:"Atlas Model", model:"atlas", key:"test-only", endpoint:"https://api.openai.com/v1"}, "model");
    await send("proj-generate", {}, "generate");
    await page.close();
    page = await context.newPage();
    await page.goto(origin+"/#/project?repo=acme%2Fatlas&tab=report");
    await page.locator(".analysis-paper").waitFor({timeout:20000});
    await page.locator("#notice-button").click();
    await page.locator('[data-activity="open"]').first().click();
    await page.locator(".analysis-paper").waitFor();
    const article = page.locator(".analysis-paper");
    const sourceCount = await article.locator('a[href^="https://"]').count();
    assert.ok(sourceCount > 1, "Repository sources are visible");
    assert.match(await article.innerText(), /Atlas 绘制地图/);
    const sections = await article.locator("section").count();
    assert.ok(sections > 0, "Report has rendered sections");
    await nav("history");
    await page.reload();
    await page.locator(".history-item a").first().click();
    assert.match(await page.locator(".analysis-paper").innerText(), /Atlas 绘制地图/);
    await nav("favorites");
    await action("person-open").filter({hasText:"acme/atlas"}).waitFor();
    await logout();
    await register("OtherReader");
    await nav("history");
    await page.locator(".personal-empty").waitFor();
    assert.equal(await page.locator(".history-item").count(), 0);
    await nav("favorites");
    await page.locator(".personal-empty").waitFor();
    assert.equal(await action("person-open").count(), 0);
    await nav("models");
    await form("person-model").waitFor();
    assert.equal(await action("person-edit").count(), 0);
    await logout();
    await send("person-login", {login:"AtlasReader", password}, "login");
    await nav("history");
    await page.locator(".history-item").waitFor();
    assert.deepEqual(errors, []);
    console.log(JSON.stringify({rankingRows:rankingCount,reportSections:sections,sourceLinks:sourceCount,
      reloadHistory:true,isolatedAccounts:2,relogin:true,pageErrors:errors}));
  } finally {
    await browser.close();
  }
}

main().catch(err => {console.error(err); process.exitCode = 1;});
