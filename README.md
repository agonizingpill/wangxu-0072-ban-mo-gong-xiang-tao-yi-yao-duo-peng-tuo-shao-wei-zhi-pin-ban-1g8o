# 班模 · 共享陶艺窑多棚托烧位置拼班

南院共享陶艺窑每个炉班接受不同棚的陶件。值班师过去把烧成说明贴在盒上，按架位经验估温。热负荷造成同一窑不同架位温度差，分开建单又可能漏掉不可共烧釉色，收齐许可也未必代表托盘已经放上去。班模合并炉班、棚位热史、釉料兼容、逐架实载记录。

```sh
cp .env.example .env
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl http://127.0.0.1:18651/health
```

网关 18651，API 19651，数据库 18151。查看 `GET /openapi.json`，使用 `POST /auth/login` 获取 Bearer token。主管 `admin/admin-wangxu-demo` 排炉班、签位和装好卡。场务 `operator/operator-wangxu-demo` 收件、提拼班测试和见证实装。阅读员 `viewer/viewer-wangxu-demo` 查各架预测与实物凭据。

1. 12 月 2 日 13:35 核对 `SHIFT-PM`，`KILN-IX` 的上架 TOP、下架 LOW，炉温设置 1,020°C，保温 20 分钟。
2. 收甲棚 3.2 kg 的 6 件透明釉托烧件。丙棚也交 4 件同釉族。光入独立申请，盐釉和透明釉在这个共享炉班也不可相邻拼烧。
3. worker 分架训练单调直方图提升回归，以设置温度、保温和实重为特征，36 个同窑同架样本。对设置温度和时间单调非降，对实重单调非升。
4. 核各件要求的有效温度；想要 1,100–1,170°C 的件保留估计但不能签位。已有同班签位继续占用，重复棚位或不相容邻批均不能批准。
5. 值班员按许可在非重复托盘上见证 TOP 放 6 件、LOW 放 4 件。错架、错件或少一件都阻断。
6. 见证到齐后，主管签装载交接卡。系统仅生成模拟排班与装载凭据。

## 实重复核与整度炉温

托盘装上架才知道实重。许可上的各架称齐后，系统沿用架位和保温时长，按实重在热史覆盖范围内找各批估温都合格的整度炉温，选离原设定最近的，同距取低。`POST /permits/{permit}/weighings`（或 `POST /slots/{slot}/weighings`）每架记一次实重，`weigh_ref` 为客户端幂等键：同次复称断线重试返回 `duplicate: true` 且不重复入账，改重量的复称要用新 `weigh_ref` 并作废旧估温。复称和签卡同时提交时复称先记上；任何一架超承重、超热史或找不到共同炉温就 `blocked`，交接卡 `POST /slots/{slot}/ready` 缓签并被 409 拒绝。卡先签好则封存签字时的炉温、实重和各架估温，之后不能复称。`GET /slots/{slot}` 返回 `forecast`（炉温、各架实重与估温）、`weighings` 和卡上封存的 `card_shelves`，供炉班核对。

后端由 Python 3.11/FastAPI、PostgreSQL、Redis、worker、Nginx 组成五服务。源码在 `backend/domain`，业务迁移在 `backend/migrations`，种子用 `backend/scripts/seed_demo.py`。角色见 `001_core.sql`，釉族与状态见 `kiln_inventory.py` 和业务迁移。本地安装 `backend/requirements.txt` 后配置数据库、Redis、JWT，并在 `backend` 运行 `uvicorn main:app` 和 `python -m core.queue_worker`。许可证见 [LICENSE](LICENSE)。
