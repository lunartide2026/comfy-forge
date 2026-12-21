# ComfyForge — 异步 AI 生图任务调度与资产管理平台

面向**临时/按需 GPU 算力（如 Google Colab ComfyUI）**设计的轻量级异步任务调度与生图资产管理平台。  
通过「低配 VPS 控制面 + PostgreSQL 事务队列 + 纯出站 GPU Worker + Cloudflare R2 对象存储」架构，解决云端临时算力无固定公网 IP、随时断线、小盘 VPS 存不下图片、以及历史生成参数难以检索和复现的问题。

---

## 核心特性

- **无内网穿透的纯出站算力接入**：GPU Worker（Google Colab / 本地显卡）主动向控制面发起 HTTP 请求完成注册、心跳续租、抢单与结果回传，无需配置 ngrok、FRP 或公网端口。
- **PostgreSQL 事务级任务队列**：基于 `SELECT ... FOR UPDATE SKIP LOCKED` 实现多 Worker 并发防重抢单，结合部分索引（Partial Index）与后台 Reaper 协程自动回收超时租约、标记离线节点。
- **可插拔对象存储（Cloudflare R2 / 本地挂载）**：通过 S3v4 协议对接 Cloudflare R2，实现控制面与图片存储彻底解耦（VPS 零图片磁盘占用），支持一键下载原图与「先删 R2 对象、再删数据库记录」的同步清理。
- **工作流模板与多模型管理**：使用 PostgreSQL `JSONB` 管理 ComfyUI 工作流版本，内置 FLUX 3 Image Klein（INT8 / BF16）与 SDXL 预设，前端切换模型自动联动工作流与推荐采样参数；支持一键复现任意历史任务参数。
- **多维历史资产检索**：基于 PostgreSQL `pg_trgm` GIN 索引与 `JSONB` GIN 索引，支持按 Prompt 模糊关键词、模型名、精确 Seed 与执行节点快速过滤。
- **轻量安全防护与自动化部署**：内置 `.env` 控制的 HTTP Basic Auth 密码锁（恒定时间比对）与 Worker 独立 `X-Worker-Token` 鉴权；配置 GitHub Actions 实现 push `main` 自动检查、SSH 部署与健康检查。

---

## 系统架构

```text
[浏览器 Web 控制台 / API 调用方]
          │ HTTP (Basic Auth 密码锁保护)
          ▼
    [Nginx 反向代理]
          │
          ▼
   [FastAPI 控制面] ◀── 后台 Reaper 协程 (每 10s 回收超时租约 / 标记离线节点)
     │          │
     │          └── S3v4 (boto3) ──▶ [Cloudflare R2 对象存储] (零流量费直出图片)
     ▼
  [PostgreSQL 16]
    ├─ workflows (JSONB 工作流模板与版本管理)
    ├─ workers   (GPU 节点信息、在线状态与心跳时间)
    ├─ jobs      (状态机 + FOR UPDATE SKIP LOCKED 抢单 + 租约)
    └─ assets    (pg_trgm + JSONB GIN 索引多维检索)
          ▲
          │ 纯出站 HTTP + X-Worker-Token (注册 / 心跳续租 / 抢单 / 上传原图)
   ┌──────┴───────────────────────┐
[Mock Worker (本地联调)]   [Colab ComfyUI Worker (T4 / L4 / A100)]
```

---

## 技术栈

| 层级 | 技术选型 |
|---|---|
| 后端控制面 | Python 3.12、FastAPI、SQLAlchemy 2.0、Alembic |
| 数据库与队列 | PostgreSQL 16（`FOR UPDATE SKIP LOCKED`、`JSONB`、`pg_trgm`） |
| 对象存储 | Cloudflare R2（`boto3` S3v4，支持自动回退本地存储） |
| 反向代理与容器化 | Nginx 1.27、Docker Compose |
| 算力执行端 | ComfyUI + `httpx` / `Pillow`（附带 Colab 一键自动启动 Notebook） |
| CI/CD | GitHub Actions（语法检查 + SSH 自动构建部署 + `/health` 探活） |

---

## 目录结构

```text
comfy-forge/
├── app/
│   ├── api/                 # REST 路由：jobs / workflows / workers / assets
│   ├── services/
│   │   ├── job_service.py   # SKIP LOCKED 抢单、租约续期、超时回收、结果提交
│   │   └── storage.py       # Cloudflare R2 (S3v4) / 本地双后端读写与删除
│   ├── config.py            # Pydantic Settings 环境变量配置
│   ├── models.py            # SQLAlchemy ORM 模型与复合/部分/GIN 索引定义
│   └── main.py              # FastAPI 入口、Basic Auth 中间件、Reaper 协程
├── alembic/                 # PostgreSQL 数据库迁移脚本
├── workers/
│   ├── base_worker.py       # 通用 Worker 生命周期（注册、心跳线程、轮询抢单）
│   ├── colab_comfy_worker.py# 对接本机 ComfyUI API (127.0.0.1:8188) 执行生图
│   └── mock_worker.py       # 无需 GPU 的本地联调/压测模拟节点
├── workflows/               # ComfyUI API 格式工作流模板 JSON（FLUX 3 / SDXL）
├── colab/
│   └── ComfyForge_Worker_Auto.ipynb  # Colab Pro 一键自动上线算力 Notebook
├── web/index.html           # 单页 Web 控制台（任务提交、节点监控、资产画廊）
├── deploy/nginx.conf        # Nginx 反向代理配置
├── tests/                   # 并发抢单测试（test_concurrency.py）与端到端验证
├── docker-compose.yml       # PostgreSQL + FastAPI + Nginx (+ Mock Worker) 编排
└── .github/workflows/deploy.yml  # GitHub Actions CI/CD 流水线
```

---

## 快速启动（本地 / Ubuntu VPS）

### 1. 准备环境变量

```bash
git clone https://github.com/lunartide2026/comfy-forge.git
cd comfy-forge
cp .env.example .env
```

按需修改 `.env`（**`.env` 已加入 `.gitignore`，切勿提交到仓库**）：

```env
# 必填：数据库密码与 Worker 鉴权密钥
POSTGRES_PASSWORD=请替换为强密码
WORKER_TOKEN=请替换为随机强Token

# 推荐（公网部署）：开启 Web 控制台与 API 密码锁（留空则关闭）
ADMIN_USERNAME=admin
ADMIN_PASSWORD=请替换为管理密码

# 可选：配置 Cloudflare R2 后自动切换为 R2 存储，不填则默认存本地 ./data/assets
STORAGE_BACKEND=auto
R2_ENDPOINT_URL=https://<account_id>.r2.cloudflarestorage.com
R2_BUCKET_NAME=comfy-forge-assets
R2_ACCESS_KEY_ID=<your_access_key_id>
R2_SECRET_ACCESS_KEY=<your_secret_access_key>
R2_PUBLIC_BASE_URL=https://pub-<hash>.r2.dev
```

### 2. 启动服务

- **本地开发体验**（含 `mock-worker`，无需真实 GPU）：
  ```bash
  docker compose up -d --build
  ```
- **VPS 生产部署**（仅启动控制面，等待外部 Colab GPU 接入）：
  ```bash
  docker compose up -d --build postgres api nginx
  ```

启动后访问：
- Web 控制台：`http://<你的IP或localhost>:8080`
- Swagger API 文档：`http://<你的IP或localhost>:8080/docs`
- 健康检查：`http://<你的IP或localhost>:8080/health`（返回存储后端与密码锁状态）

### 3. 并发抢单测试（验证 `SKIP LOCKED`）

```bash
docker compose stop mock-worker
python tests/test_concurrency.py
docker compose start mock-worker
```

---

## 接入 Google Colab 真实算力

推荐使用仓库自带的 [colab/ComfyForge_Worker_Auto.ipynb](colab/ComfyForge_Worker_Auto.ipynb)：

1. 将 Notebook 上传至 Google Drive 并用 Google Colab 打开，选择 GPU 运行时（T4 / L4 / A100）。
2. 在 Colab 左侧钥匙图标 **Secrets** 中配置 3 个密钥（无需每次手动输入 Token）：
   - `HF_TOKEN`：Hugging Face Read Token（用于拉取 FLUX 3 模型权重）
   - `COMFYFORGE_API_URL`：VPS 控制面地址（例如 `http://<VPS_IP>:8080`）
   - `COMFYFORGE_WORKER_TOKEN`：与 VPS `.env` 中一致的 `WORKER_TOKEN`
3. 按 `Ctrl + F9` 全部运行：脚本会自动通过 `nvidia-smi` 识别显存规格（< 35GB 自动选 INT8 权重，≥ 35GB 自动选 BF16 权重）、拉起 ComfyUI 并注册到控制面。

> **说明**：使用完毕后直接在 Colab 点击「断开连接并删除运行时」即可；控制面会在 45s 无心跳后自动将该节点标记为 `offline`，若有未完成任务会在租约到期（60s）后自动重新入队。

---

## GitHub Actions 自动部署（CI/CD）

仓库已内置 [.github/workflows/deploy.yml](.github/workflows/deploy.yml)：

1. 在 VPS 上生成专用 SSH 部署密钥并将公钥加入 `~/.ssh/authorized_keys`。
2. 在 GitHub 仓库 `Settings -> Secrets and variables -> Actions` 中配置：
   - `VPS_HOST`：VPS 公网 IP 或域名
   - `VPS_USER`：SSH 登录用户名（如 `root`）
   - `VPS_SSH_KEY`：部署私钥完整内容
   - `VPS_PORT`：可选，默认 `22`
3. 每次推送到 `main` 分支，流水线会自动执行：
   `Python 语法/导入检查` → `SSH 拉取代码` → `重建 postgres/api/nginx` → `轮询验证 /health` → `清理悬空旧镜像`。

---

## 核心工程设计要点

1. **为什么用 PostgreSQL `FOR UPDATE SKIP LOCKED` 替代独立消息队列？**
   - AI 生图属于低 QPS、单任务耗时数十秒的场景，单库事务队列即可满足并发防重消费，同时彻底消除「任务表状态」与「消息队列状态」之间的双写一致性问题，显著降低 1GB 内存小规格 VPS 的内存与运维成本。
   - 配合部分索引 `idx_jobs_pending_created ON jobs (created_at) WHERE status = 'pending'`，抢单 SQL 仅扫描待处理行。
2. **如何防止掉线 Worker 恢复后覆盖新结果（Fencing 校验）？**
   - 任务被抢占后写入租约截止时间 `lease_expires_at`，Worker 后台线程每 15s 发送心跳续租。
   - 提交完成结果时，在 `FOR UPDATE` 行锁下严格校验 `job.status == 'running' AND job.worker_id == worker_id`，不匹配直接返回 `409 Conflict`。
3. **小磁盘 VPS 如何承载大量高清生成图？**
   - 引入存储抽象层 `app/services/storage.py`，通过 S3v4 协议对接 Cloudflare R2（10GB 免费额度、零出口流量费），图片直链由 R2 边缘节点分发；删除资产时优先删除 R2 对象，成功后再提交数据库删除，避免产生孤儿对象。
4. **公网暴露端口的安全边界如何设计？**
   - 浏览器入口与管理接口（`/`、`/api/jobs`、`/api/workflows`、`/api/assets`、`/docs`）统一由 HTTP Basic Auth 中间件保护；
   - 算力节点上报接口（`POST /api/workers/*`）豁免 Basic Auth，独立使用 `X-Worker-Token` 鉴权，两者均采用 `secrets.compare_digest` 防止时序攻击。
