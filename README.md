# 资产工单管理 API

使用模拟账号与资产演示完整的报障流程。提报人提交资产故障工单，处理人领取并记录处理结果，提报人确认关闭。每次状态变更都能查询操作人和变更时间。

技术栈为 Python、FastAPI、SQLAlchemy、SQLite、JWT 和 pytest。

## 快速演示

在项目目录下使用 Python 3.11 或更新版本。演示脚本会创建临时数据库，通过 FastAPI TestClient 执行完整流程，退出时自动清理数据库。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m scripts.demo
python -m pytest -q
```

演示输出包含创建、领取、解决和关闭的状态、重复领取返回的 HTTP 409，以及对应的四条操作记录。

## 打开交互式接口文档

```bash
python -m scripts.seed_demo
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

初始化命令会要求输入演示密码，创建 `reporter`、`reporter2`、`agent`、`agent2` 和三项模拟资产。重复运行会保留已有账号和密码。

1. 打开 [Swagger UI](http://127.0.0.1:8000/docs)，使用 `POST /auth/token` 以 `reporter` 登录。把响应里的 `access_token` 复制到页面顶部的 **Authorize**。
2. 用 `GET /assets` 查看资产 ID，再用 `POST /tickets` 提报工单。例如 `{"asset_id":1,"title":"服务响应超时"}`。
3. 切换到 `agent` 的令牌，向 `POST /tickets/{ticket_id}/transitions` 依次提交 `{"action":"claim"}`、`{"action":"resolve","note":"服务响应已恢复"}`。
4. 切回 `reporter` 的令牌，用 `{"action":"close"}` 确认关闭。打开 `GET /tickets/{ticket_id}/events` 查看操作记录。

数据默认写入项目目录的 `workorders.db`。可以通过 `WORKORDER_DATABASE_URL` 指定其他 SQLite 文件。JWT 默认使用进程启动时生成的密钥，重启后需要重新登录。需要在本机跨重启保留令牌时，可设置固定的 `WORKORDER_JWT_SECRET`。

## 业务规则

| 操作 | 操作者 | 状态变化 |
| --- | --- | --- |
| 提报 | 提报人 | 创建为 `open` |
| 领取 | 处理人 | `open` → `in_progress` |
| 解决 | 领取该工单的处理人 | `in_progress` → `resolved`，必须填写处理说明 |
| 关闭 | 创建该工单的提报人 | `resolved` → `closed` |

处理人可以查看工单队列。提报人只可查看自己创建的工单及其记录。工单列表支持按状态、资产筛选，按 ID 倒序，使用 `limit` 和 `offset` 分页。

## 数据一致性与权限

- **并发领取**　更新时把原状态写进 SQL 的 `WHERE` 条件。两个处理人同时领取开放工单时，只有一个请求成功，另一个更新零行并收到 409。
- **事务一致性**　一次事务同时提交工单状态和操作记录。测试在记录写入阶段模拟数据库错误，重查确认状态和处理人一起回滚。
- **权限和测试**　密码使用 Argon2 哈希。接口校验 JWT 后从数据库读取角色，并检查工单归属。测试覆盖不同角色、非法状态转换、并发领取、分页过滤和重启后数据保留。
