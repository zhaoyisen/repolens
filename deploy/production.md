# Linux 部署和验收

## 启动三个进程

使用带 Compose v2 的 Linux 主机、可通过内网连接的 MySQL 8 和 Redis 7。生产 Compose 定义 web、worker 和 scheduler，默认仅在主机 127.0.0.1:18765 发布 HTTP。域名与 TLS 证书由现有反向代理管理。

1. 在 MySQL 创建专用空库 `repolens`（字符集 utf8mb4，InnoDB）。限制账号来源为应用网络。迁移账号需在该库建表、建索引和写入；日常服务使用仅可在此库读取和修改数据的账号。部署主机和库如果分开，使用可信内网连接。
2. 在项目目录执行下面的命令。编辑 .env，填入容器可达的数据库和 Redis 地址、域名、GitHub Token 和加密密钥。容器中的 localhost 只指容器自身，示例中的 host.docker.internal 指 Docker 主机；已有服务须允许来自应用网络的连接。Redis 使用专用凭据。请按 URL 编码连接密码中的特殊字符。
3. 单独生成生产 Fernet 密钥并保存到受控密钥存储，与备份配套管理。可用下面的 Python 命令将密钥追加到受保护的空配置模板（先删除模板中的空键行）。该值需要在三个进程间保持一致，镜像升级时沿用。
4. 先运行版本化迁移，再启动服务。首发空库，用户自行注册。榜单首次采集后可见，有可核实的基线后才显示七天净增数。

```sh
umask 077
cp .env.example .env
docker compose build
sed -i '/^REPOLENS_FERNET_KEY=$/d' .env
docker run --rm --entrypoint python repolens:local -c "from cryptography.fernet import Fernet; print('REPOLENS_FERNET_KEY='+Fernet.generate_key().decode())" >> .env
# 编辑 .env，设置连接信息和 REPOLENS_PUBLIC_ORIGIN
# 迁移配置复制自运行配置，仅将数据库连接替换为本库 DDL 账号
REPOLENS_ENV_FILE=/secure/repolens-migrate.env docker compose run --rm web python -m database migrate
# .env 使用运行账号
docker compose up -d
docker compose ps
```

迁移工具校验已应用脚本的校验和。对现有版本新增顺序编号的脚本。数据库错误会使启动失败。在同一库运行多份 worker 时，全站和每人并发上限须使用相同配置。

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
