## Problem（症状 / 触发条件）

`backend/README.md` 的模块化审计表里挂着三处「冗余但未删」的登记项，登记完没人清理，
仓库因此持续膨胀，接手的人还得自己逐个 grep 才能判断哪条登记项现在仍然成立。

1. `backend/config/app_info.py` 的 `APP_ROUTES['metrics']` 没有任何挂载点消费，键值随路由表一起漂移。
2. `backend/executions/` 没有 `models.py`、没有 `migrations/`、也不在 `INSTALLED_APPS`，
   但 `backend/config/urls.py` 仍然挂了它的两条路由，看不出这个 app 到底是空壳还是真在用。
3. `backend/gaf_ai/urls.py` 末尾又嵌套了一次 `qa/`，同一套 QA 路由同时挂在两个前缀下，
   改一处路由要在两处确认。

触发条件：读 `backend/README.md` 想确认哪条登记项还成立，必须自己把三个文件读完才能定论。
影响范围：只涉及路由表与 URLConf，不涉及数据模型与迁移；但判断错方向去删有消费方的路由，
会让前端请求直接 404，所以每条都必须先取证再动刀。
