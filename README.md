# 纸盒封签压合组合

白岸馆藏装帧车间的纯后端工作流。由压合试片记录驻留秒数、含湿量和纸张克重，校验联合项能否解释剥离力。发布组合强度估计和弱封签复核名单，供包装工艺小试。

## 目录结构

```text
├── backend/                   构建 FastAPI 服务和后台计算进程
│   ├── migrations/            PostgreSQL 建表脚本，定义用户、数据集、计算任务和审核记录
│   ├── scripts/               装载演示账号和样本数据
│   │   └── seed_demo.py       创建演示用户并导入本项目的样本批次
│   ├── src/                   API 和后台任务共用的 Python 源码
│   │   ├── app.py             FastAPI 应用入口，挂载路由和中间件
│   │   ├── worker.py          后台进程入口，领取并执行队列中的计算任务
│   │   ├── domain/            纸盒封签压合组合的输入约束、算法和样本生成逻辑
│   │   │   ├── contract.py    定义观测字段、取值范围和计算参数
│   │   │   ├── algorithm.py   实现多项式交叉项
│   │   │   └── fixture.py     生成演示用的合成观测数据
│   │   ├── models/            读写 PostgreSQL 中的用户、数据集、任务和审计记录
│   │   ├── routes/            提供登录、数据集导入、任务查询和结果审核接口
│   │   ├── schemas/           校验数据集和计算任务的请求字段
│   │   └── services/          处理数据导入、执行计算，并导出审核通过的结果
│   ├── Dockerfile             构建 API 和后台进程共用的镜像
│   └── requirements.txt       后端 Python 依赖
├── gateway/                   Nginx 入口配置，将 HTTP 请求转发至后端 API
└── docker-compose.yml         配置网关、API、后台进程、PostgreSQL 和 Redis
```

## 本机启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18233/healthz
curl --fail http://127.0.0.1:18233/api/workflow
```

直接访问 API 使用端口 19233，通过网关使用 18233，PostgreSQL 映射至 17733。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `seal-coupon-p02.csv` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-seal-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/seal-coupons` 定位 `seal-coupon-p02.csv`。自有批次通过 `POST /api/seal-coupons` 以名称和 JSON 行导入。CSV 文件通过 `POST /api/seal-coupons/csv?name=<文件名>` 上传，请求类型为 `text/csv`。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。通过 `GET /api/runs/{id}/triage` 分页取得待复核项。180 枚、12 卷的回读在 2 秒内完成；请求重试（同一 `Idempotency-Key`）返回同一运行，放行状态与弱签清单保持不变。
5. 审核员检查 多项式交叉项 指标 `interaction_gain`。门槛为 ≥ 0.05 且多数卷自身留出增益为正；低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。`approve` 需要放行判定 `release_ready` 为真；分组不足时只能拒绝。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18233/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-seal-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `id` | 批次内唯一，1–48 字符 |
| `roll_id` | 可选，1–48 字符；同卷试片共用同一卷号 |
| `dwell_s` | 0.5–12 |
| `humidity` | 20–85 |
| `stock_gsm` | 50–400 |
| `peel_n` | 0–40 |

### 纸卷分组放行

同卷切出的试片不是独立证据，因此校验按卷分组：整卷要么全部用于拟合，要么整卷留出，绝不跨在两侧；拟合与评分时每卷总权重相同。这样同一卷多录几枚只会增加该卷的采样点，不会放大它在结论中的分量。试片导入顺序不影响结果（计算按 `id` 排序）。

带 `roll_id` 的批次必须整批标注；只标注一部分会被拒绝（`invalid_observations`）。未标注卷号的旧批次按试片逐条校验，沿用原门槛。

`interaction_gain` 取各单元（每卷，旧批次为每枚试片）留出增益的中位数，每单元一票。放行需同时满足：

1. 中位增益 ≥ 0.05；
2. 严格多数卷自身留出增益为正。

因此无改善批次不能靠某一有利卷过关；真正在多数卷上有效的批次也不会因个别不利卷停试。只有一卷的批次无法留出独立证据，返回 `insufficient_rolls` 并沿用 `repeat_seal_coupon_test`。响应中的 `release_ready`、`reason`、`units`、`supported_units` 和 `triage` 的 `next_action` 均反映上述判断；审核通过也以 `release_ready` 为准。

调优字段为 `ridge_alpha`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子并生成 12 卷 180 枚乱序试片，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。

本地开发可在宿主机运行 Python 3.11。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
