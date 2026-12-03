# RepoLens

公开 GitHub 项目发现、中文 AI 分析与个人收藏。前端和 API 由同一个 Python 服务提供，生产数据保存在 MySQL 8，Redis 7 缓存公开仓库资料。本机开发可使用 SQLite。

## 生产部署

生产使用 Linux Compose 运行 Web、Worker 和 Scheduler，连接已有 MySQL 8、Redis 7。部署参数见 [.env.example](.env.example)，操作步骤与恢复验收见 [生产部署手册](deploy/production.md)。

## Windows 启动

首次使用时，在 PowerShell 安装依赖并从模板创建配置文件。

```powershell
cd D:\devlop\github-tool
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path -LiteralPath .env)) { Copy-Item -LiteralPath .env.example -Destination .env }
```

在项目根目录编辑 `.env`，然后在两个 PowerShell 窗口分别运行以下命令。两个进程启动时自动读取同一份配置，修改后重启两个进程即可生效。

```powershell
cd D:\devlop\github-tool
.\.venv\Scripts\python.exe server.py
```

```powershell
cd D:\devlop\github-tool
.\.venv\Scripts\python.exe worker.py
```

打开 [RepoLens 本地站点](http://127.0.0.1:18765/)。注册账号后在「模型设置」添加服务商、模型标识和 API Key。测试连接会向选定模型发起一次真实请求。首次总结预选默认配置，同一项目下次分析预选上次成功使用的配置。生成或取证失败时保留原有历史。

## 运行配置

本地服务参数统一在项目根目录的 `.env` 修改，可选项见 [.env.example](.env.example)。对支持命令行参数的设置，优先级依次为命令行参数、进程已有的环境变量、`.env`、程序默认值。例如 `python server.py --port 8080` 可临时覆盖 `.env` 中的端口。

| 环境变量 | 用途 |
|---|---|
| REPOLENS_HOST / REPOLENS_PORT | 本地网站监听地址和端口，默认 `127.0.0.1` 和 `18765`。 |
| REPOLENS_DATA | 本机 SQLite 数据目录，默认是当前用户目录下的 `.repolens`。在 `.env` 里可填 `D:/repolens-data` 或相对于项目根目录的路径。 |
| REPOLENS_GITHUB_TOKEN | 可选，用于提高 GitHub API 配额。只需公开仓库读取权限。 |
| REPOLENS_MODEL_ENDPOINTS | 管理员允许站点用户访问的额外模型服务基地址，如内网 LiteLLM 网关。多个用英文逗号分隔。个人也可直接填写服务器可直连的公网 HTTPS 模型地址。 |
| REPOLENS_DOC_HOSTS | 允许读取的额外官方文档域名，按完整域名匹配，多个用英文逗号分隔。 |
| WECHAT_APP_ID / WECHAT_APP_SECRET | 微信开放平台网站应用凭据。 |
| REPOLENS_PUBLIC_ORIGIN | 对外访问的 HTTPS 站点地址。微信回调为此地址加 `/api/wechat/callback`，须与微信开放平台的授权回调域匹配。 |

账号密码登录可独立使用。微信授权成功后自动进入站点，已登录用户可以在账号页绑定微信。服务默认只监听本机。单机开发入口使用 Python 自带 HTTP 服务，向公网部署时需另外配置域名、TLS、反向代理与访问限制。

## 数据来源

采集线程按小时保存候选公开仓库的 Star 数，并轮询用户收藏或分析过的项目。每轮优先检查等待最久的 35 个仓库。发现默认分支提交发生变化后，在收藏、分析记录和项目页提示本人。热门榜结合近期增长加速度和 GitHub 周榜，升星榜按已观测项目的滚动 168 小时净增排列。生产空库首次采集前显示空榜，开发模式可显示注明日期的历史快照。只有具备可核实基线或确认在窗口内创建的仓库才会参与净增排名。候选来自 Trending 和公开搜索，覆盖面受 GitHub 接口配额与搜索数量限制。

仓库分析固定到提交，读取目录、README、Skill、示例和操作文档，并向模型提供编号来源。已有历史时同时读取两次提交的差异。生成结果、使用的模型和依据版本按用户保存。对于大型仓库，结果中的「取证范围」说明读取上限或缺失资料。

## 验证

```powershell
python -m unittest discover -v
```

### 本地集成测试

默认测试使用临时 SQLite 和固定上游响应。设置 `REPOLENS_TEST_MYSQL_URL` 和 `REPOLENS_TEST_REDIS_URL` 后，可运行真实服务测试。请使用独立的 MySQL 8 测试库（库名以 `repolens_test_` 开头）和临时 Redis 7；跨服务测试会写入测试数据。生产环境变量与测试配置分开设置。

```powershell
python -m unittest test_production_flow -v
python tests/check-service-ui.py
```

浏览器测试使用 Node.js、Playwright 和 Chromium；在 Windows 上默认使用 Edge。可用 `PLAYWRIGHT_PATH` 和 `CHROME_PATH` 指定模块和浏览器可执行文件。

## 许可证

RepoLens 源码采用 [MIT 许可证](LICENSE)。
