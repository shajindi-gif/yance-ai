# B1 高企材料清单预览 · 本地验收

业务提交 `42801e6`，分支 `feat/b1-material-pack`。迁移 `20261205_0057`。当前完成的是项目内的材料来源预览。

## 结果

项目工作稿页仅对开关开启的租户展示高企材料清单。服务端核验批次开闭、项目企业的省市、公示政策当前版本、原文哈希、附件清单及逐项定位。缺目录、错地域、过期或无法定位的材料均明示待核验。通过目录映射的篇目标出已有模板，预览调用模型次数为 0。本批还没有生成整包、跨稿数字冲突校验、B1 专用订单和授权导出。既有 `APPLICATION_PLAN` 的新订单仍关闭。

## 验收

- 本机隔离 PostgreSQL 18 加 pgvector。迁移至 0057，回退至 0056，重放 0057 并执行 `alembic check`。
- `ruff check app tests alembic` 通过。用 `APP_ENV=test PYTHONPATH=.` 生成并核对 `scripts/export_openapi.py --check`。
- 全量 `python -m pytest -o addopts= -q -p no:cacheprovider --tb=short`，585 通过、6 个真实园区语料用例跳过。新增 B1 用例在实现前失败，首轮实现后通过，最终重跑通过。
- `npm run lint`、`npm run typecheck`、`npm run test:unit`（18 项）、`npm run build` 通过。构建后端地址指向本机隔离端口。
- Chromium 在 390 和 1440 像素，用本地 Next.js、FastAPI 及真实隔离数据库打开合成项目。验证工作稿页材料名称、展开逐字原文、页面无横向溢出且没有浏览器脚本错误。浏览器非本机请求被拦截。
- 运行共享门槛的等效步骤。共享脚本固定指向另一个有未提交修改的工作目录，本次验证在独立工作树完成。没有访问生产或使用真实客户资料。

## 试点与回退

隔离环境迁移后保留默认关闭开关。待审核一个真实高企批次后，运营生成受控 JSON，字段为版本号 `schema_version=1`、`window_id`、`version_sha256`、`official_url`、`province`、`city`、`attachment_sha256s`、`materials`。材料字典键为该政策版本的 `RequiredMaterial.id`，当前唯一支持值为 `rd_statement`。按审核结果填写，不使用示例身份或来源，配置通过 `B1_MATERIAL_PACK_MANIFEST` 指向既有受限文件。预览必须额外开启租户开关。正式上架还要等完整交付测试与单独授权。

关闭租户开关即可关闭入口。应用可切回 3b09541；保留 0057 的新增开关行，旧应用不会使用。隔离库已验证降级，正式回退不要求降级数据库。
