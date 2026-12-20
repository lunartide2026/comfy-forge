# ComfyForge — 异步 AI 生图任务调度与资产管理平台

面向**不稳定免费算力（如 Google Colab ComfyUI）**设计的轻量级异步任务调度与生图资产管理平台。  
通过「VPS 控制面 + PostgreSQL 事务队列 + 纯出站 Worker 节点」架构，解决免费 GPU 节点公网 IP 变动、随时掉线、多节点重复抢单及历史生成参数难以复现的问题。

## 核心架构

```text
[Web 面板 / API 调用方]
          │ HTTP
          ▼
    [Nginx 反向代理] ──▶ /static/assets/ (直出本地挂载图片)
          │
          ▼
  [FastAPI 控制面] ◀── 后台 Reaper 协程 (每 10s 回收超时租约 / 标记离线节点)
          │
          ▼
   [PostgreSQL 16]
    ├─ workflows (JSONB 模板版本管理)
    ├─ workers   (节点状态与心跳时间)
    ├─ jobs      (状态机 + FOR UPDATE SKIP LOCKED 抢单 + 租约)
    └─ assets    (pg_trgm + JSONB GIN 索引多维检索)
          ▲
          │ 纯出站 HTTPS (注册 / 心跳续租 / 抢单 / 回传图片，无需内网穿透)
   ┌──────┴──────┐
[Mock Worker]  [Colab ComfyUI Worker]
```

## 快速启动（本地 / VPS）

```bash
cp .env.example .env
docker compose up -d --build
```

启动后访问：
- Web 控制台：`http://localhost:8080`
- Swagger API 文档：`http://localhost:8080/docs`
- 健康检查：`http://localhost:8080/health`

### 验证多 Worker 并发抢单（`SKIP LOCKED`）

```bash
# 先停掉默认 mock-worker 避免干扰计数，再跑并发抢单测试
docker compose stop mock-worker
python tests/test_concurrency.py
docker compose start mock-worker
```

## 接入真实 Google Colab ComfyUI

在 Colab 启动 ComfyUI（默认 `http://127.0.0.1:8188`）后，在另一个 Cell 运行：

```bash
git clone <你的仓库地址> comfy-forge
cd comfy-forge
pip install httpx pillow

export API_BASE_URL=http://<你的VPS公网IP或域名>:8080
export WORKER_TOKEN=<与VPS .env 一致的 WORKER_TOKEN>
export WORKER_ID=colab-t4-01
python -m workers.colab_comfy_worker
```

Colab 侧只需发起出站 HTTP 请求，不需要配置 ngrok/cloudflared 或公网端口；若 Colab 断线，控制面会在租约到期（默认 60s）后自动将该任务放回 `pending` 队列等待其他节点接管。

## Ubuntu VPS 自动部署（GitHub Actions）

1. 在 VPS 上拉取代码到 `/opt/comfy-forge` 并配置好 `.env`（**切勿提交 `.env` 到 Git**）。
2. 在 GitHub 仓库 Settings → Secrets 中配置：`VPS_HOST`、`VPS_USER`、`VPS_SSH_KEY`（可选 `VPS_PORT`）。
3. 推送到 `main` 分支后，`.github/workflows/deploy.yml` 会自动执行语法检查并通过 SSH 触发 `git pull && docker compose up -d --build`。

## 核心工程设计与面试要点

1. **为什么直接用 PostgreSQL `FOR UPDATE SKIP LOCKED` 做队列而不是额外引入 Redis/RabbitMQ？**
   - 生图任务属于低 QPS、高耗时（秒级~分钟级）任务，PostgreSQL 事务锁队列即可满足并发防重消费，同时避免任务状态与消息队列之间的双写一致性问题，运维复杂度更低。
   - 通过部分索引 `idx_jobs_pending_created ON jobs (created_at) WHERE status = 'pending'`，抢单查询只扫描待处理行，索引体积小、命中率高。
2. **如何防止掉线 Worker 恢复后把旧结果覆盖掉？**
   - 引入任务租约（`lease_expires_at`）与所有权校验（Fencing）：Worker 执行期间每 15s 通过心跳续租；提交结果时在 `FOR UPDATE` 行锁下校验 `job.status == 'running' AND job.worker_id == worker_id`，不匹配直接返回 `409 Conflict`。
3. **历史生图检索如何优化？**
   - 对 `assets.prompt` 启用 `pg_trgm` 扩展并建 GIN 索引（`gin_trgm_ops`），让 `ILIKE '%keyword%'` 中间模糊匹配也能走索引；对 `assets.metadata_json` 建 GIN 索引支持 `@>` 精确过滤任意扩展字段。
