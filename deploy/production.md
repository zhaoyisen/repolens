# Linux 部署和验收

## 启动三个进程

使用带 Compose v2 的 Linux 主机、可通过内网连接的 MySQL 8 和 Redis 7。生产 Compose 定义 web、worker 和 scheduler，默认仅在主机 127.0.0.1:18765 发布 HTTP。域名与 TLS 证书由现有反向代理管理。

1. 在 MySQL 创建专用空库 `repolens`（字符集 utf8mb4，InnoDB）。限制账号来源为应用网络。迁移账号需在该库建表、建索引和写入；日常服务使用仅可在此库读取和修改数据的账号。部署主机和库如果分开，使用可信内网连接。
2. 在项目目录编辑 `.env`。模板默认供本机 SQLite 使用。生产部署须取消 `REPOLENS_PUBLIC_ORIGIN`、`REPOLENS_MYSQL_URL` 和 `REPOLENS_REDIS_URL` 的注释，填写实际 HTTPS 站点地址和容器可达的服务地址。示例中的 `host.docker.internal` 指 Docker 主机。限制数据库及 Redis 的连接来源，为 Redis 使用专用凭据，并按 URL 编码密码中的保留字符。反向代理覆盖 `X-Real-IP` 后启用 `REPOLENS_TRUST_PROXY=1`。按需填写 GitHub Token。
3. 首次部署时生成生产 Fernet 密钥并保存到受控密钥存储，与备份配套管理。下面的命令会把密钥追加到新配置中。三个进程共用该密钥，升级或恢复已有站点时沿用原值。
4. 先运行版本化迁移，再启动服务。首发空库，用户自行注册。榜单首次采集后可见，有可核实的基线后才显示七天净增数。

```sh
umask 077
[ -f .env ] || cp .env.example .env
docker compose build
# 仅用于首次部署，新模板的密钥行以 # 开头
grep -q '^REPOLENS_FERNET_KEY=' .env || docker run --rm --entrypoint python repolens:local -c "from cryptography.fernet import Fernet; print('REPOLENS_FERNET_KEY='+Fernet.generate_key().decode())" >> .env
# 编辑 .env，按上文启用并填写生产参数
# 迁移配置复制自运行配置，仅将数据库连接替换为本库 DDL 账号
REPOLENS_ENV_FILE=/secure/repolens-migrate.env docker compose run --rm web python -m database migrate
# .env 使用运行账号
docker compose up -d
docker compose ps
```

迁移工具校验已应用脚本的校验和。对现有版本新增顺序编号的脚本。数据库错误会使启动失败。在同一库运行多份 worker 时，全站和每人并发上限须使用相同配置。

## GitHub 出口故障排查

当公开项目页和分析任务同时提示“无法连接 GitHub”时，先在部署主机的 Compose 项目目录执行下面的只读探测。如果部署时指定了 Compose 文件、项目名或环境文件，沿用同一组参数和 `REPOLENS_ENV_FILE`。这段命令在容器内匿名访问 `backnotprop/plannotator`，每个容器有 40 秒总时限，只显示路由类型、目标主机、HTTP 状态或异常类型。旧镜像可用它验证容器现有的 `HTTPS_PROXY`、`NO_PROXY` 和证书配置。配置专用代理后，探测将改用该代理；应用本身需升级后才识别专用变量。

```sh
probe_github() {
  docker compose exec -T "$1" python -u - <<'PY'
import os, signal
from urllib.parse import urlsplit
import requests

signal.alarm(40)
with requests.Session() as client:
    client.auth = lambda req: req  # Keep every request anonymous even if .netrc exists.
    proxy = os.getenv("REPOLENS_GITHUB_PROXY")
    if proxy:
        client.trust_env = False
        client.proxies["https"] = proxy
    client.verify = os.getenv("REQUESTS_CA_BUNDLE") or os.getenv("CURL_CA_BUNDLE") or True
    print("route =", "REPOLENS_GITHUB_PROXY" if proxy else "environment (proxy or direct)")
    for method, url in (
        ("GET", "https://api.github.com/repos/backnotprop/plannotator"),
        ("HEAD", "https://github.com/backnotprop/plannotator"),
        ("GET", "https://raw.githubusercontent.com/backnotprop/plannotator/main/README.md"),
    ):
        print(urlsplit(url).hostname, end=" ", flush=True)
        try:
            with client.request(method, url, stream=True, timeout=(4, 6), allow_redirects=False) as response:
                print("HTTP", response.status_code)
        except Exception as exc:
            print(type(exc).__name__)
PY
}
probe_github web
probe_github worker
probe_github scheduler
```

对这些已知公开地址，HTTP 200 表示该路径可达。403 或 429 表示已收到 HTTP 响应，需核对 GitHub 配额或出口访问策略。超时或 ConnectionError 时检查对应容器的 DNS 和网络出口，ProxyError 时检查容器到代理的连接及代理鉴权，SSLError 时检查证书信任。GitHub Token 用于 API 鉴权，增加配额需要先能连通 API。如果仅仓库网页连接失败，升级后应用会在检查仓库可见性时通过匿名 API 核实仓库公开状态。原始文件的可达性仍要单独检查。

如果现有出口不通且已有容器可达的可信正向代理，在生产 `.env` 中填写 `REPOLENS_GITHUB_PROXY=http://proxy.internal:3128`，将示例地址换成实际地址。使用自定义 `REPOLENS_ENV_FILE` 时编辑其指向的运行配置。支持 HTTP 或 HTTPS 代理，代理需允许 CONNECT 到 GitHub 的 443 端口。需要鉴权时，在受限权限的配置文件中填写代理 URL，用户名和密码中的保留字符要按 URL 编码。宿主机提供代理时可使用 Compose 已配置的 `host.docker.internal`，代理要监听 Docker 网桥可达的地址。留空沿用原有网络配置。

这个变量只用于服务端读取 `api.github.com`、`github.com`、`raw.githubusercontent.com` 和 `docs.github.com`。模型服务保留自己的网络配置。将含此功能的源码放到部署目录，等正在生成的任务结束后，重建镜像并重建三个应用容器，使新代码和配置生效。

```sh
docker compose build web
docker compose up -d --no-deps --force-recreate web worker scheduler
docker compose ps
```

重跑上面的容器探测。然后在 web 容器内请求项目接口，使用 `REPOLENS_PUBLIC_ORIGIN` 中的主机名和端口通过应用的 Host 校验。成功时核对 `slug` 和提交 SHA `version`。接口可能命中缓存，前面的容器探测可单独验证实时出口。

```sh
docker compose exec -T web python - <<'PY'
import json
import os
from http.client import HTTPConnection, HTTPException
from urllib.parse import urlsplit

host = urlsplit(os.environ["REPOLENS_PUBLIC_ORIGIN"]).netloc
conn = HTTPConnection("127.0.0.1", 8000, timeout=60)
try:
    conn.request("GET", "/api/repo?slug=backnotprop/plannotator", headers={"Host": host})
    response = conn.getresponse()
    print("HTTP", response.status, flush=True)
    data = json.load(response)
    if response.status == 200:
        print("slug =", data["slug"], "version =", data["version"])
    else:
        print("error =", data.get("error", response.reason))
        raise SystemExit(1)
except (OSError, HTTPException, ValueError, KeyError, TypeError) as exc:
    raise SystemExit("error = " + type(exc).__name__)
finally:
    conn.close()
PY
```

再通过站点打开实际出错的项目，用测试账号对该项目提交一次分析并检查任务结果及报告 SHA。此步骤会调用账号配置的模型。榜单采集在下一轮核对 `captured`、`status` 和 `measuredCount`。回退专用代理配置时，将变量清空，重新执行上面的容器重建命令。

## 反向代理

把下面的 location 放入该域名已有的 HTTPS server。替换域名、使用有效证书，并将 HTTP 重定向到 HTTPS。只将 web 的环回端口交给该代理；设置 REPOLENS_TRUST_PROXY=1 时代理须覆盖 X-Real-IP。Web 的请求来源和 Cookie 校验使用 REPOLENS_PUBLIC_ORIGIN。

```nginx
location / {
    proxy_pass http://127.0.0.1:18765;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-Proto https;
    proxy_read_timeout 150s;
    client_max_body_size 64k;
}
```

微信默认关闭。配置微信开放平台网站应用、回调域名、WECHAT_APP_ID、WECHAT_APP_SECRET 后先在预发布环境显式启用 REPOLENS_ENABLE_WECHAT=1，验证真实扫码、登录与账号绑定，再开放生产入口。模型服务由每位用户在系统内配置。

## 健康、故障和可观测性

- web 的 /healthz 探测数据库。worker 和 scheduler 的容器健康检查读取本进程心跳。监控 docker compose ps 的 unhealthy 和重启次数；restart 策略针对进程退出。使用 docker compose logs --since=1h 查看失败原因。
- 在采集周期后检查榜单 captured、status、candidateCount、measuredCount。连续两个小时没有新快照应排查 GitHub 配额、网络和 scheduler 心跳。Redis 故障期间检查榜单能否回读 MySQL，并从历史页打开已存报告。
- 在应用容器中执行 python ops.py 查看任务等待、失败、未读通知、采集和缓存指标。测试账号页可核对任务失败原因。监控按上游模型响应时长观察最老排队任务，持续增长时检查 Worker 健康和并发配置。缓存仅用于公开资料，报告和任务恢复以 MySQL 为准。

## 备份、恢复和回滚

在数据库主机准备受限权限的客户端配置文件，再执行一致性备份。备份 SQL 和对应版本的 Fernet 密钥分开保管。停止旧版本写入后再做不兼容的版本变更。

```sh
mysqldump --defaults-extra-file=/secure/mysql-backup.cnf --single-transaction --quick --no-tablespaces repolens > repolens-backup.sql
mysql --defaults-extra-file=/secure/mysql-restore.cnf repolens_restore < repolens-backup.sql
```

恢复前创建独立的空库 repolens_restore，恢复用应用使用独立 Redis 前缀和相同版本镜像、原 Fernet 密钥。先只启动恢复环境 web，使用测试账号验证登录、历史和模型解密，然后只在隔离环境中启动 worker 验证一笔允许的测试调用。避免恢复库中的历史待办任务触发真实付费调用。核对恢复点、表行数、抽样报告 ID 和通知状态，再将备份标记为已验证。上线前记录上一版镜像标签、配置和数据库迁移版本。若新版本失败，回退到已验证兼容当前 schema 的镜像并重启三个进程。有生产新增写入时保留当前库，先演练修正迁移或数据补偿。

## 预发布验收顺序

1. 账号 A 添加模型，提交 Superpowers，记下任务 ID；刷新、关闭页面并重新登录，从通知中心打开带 SHA 和来源的报告。核对技能、安装、更新、卸载和使用说明。分别用真实凭据测试首发支持的模型协议。
2. 账号 B 打开同一提交独立生成，检查公开资料缓存命中、两笔独立模型调用、账号间报告和通知隔离。重复点击只出现一个活动任务。
3. 在隔离环境验证模型超时、任务中断、旧模型配置删除和重复调度。确认旧报告仍可访问，没有重复成功通知；调用结果不确定的任务可手动重试。
4. 验证更换 SHA 后刷新资料，通知含前后版本；中断测试 Redis，验证数据库回退；达到 GitHub 配额时显示最近采集时间。恢复 Redis 后复查。
5. 重建容器并进行独立库恢复演练，重新检查通知、任务、报告和加密模型配置。记录实际通过项目后开放注册。
