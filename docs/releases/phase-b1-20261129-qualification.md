# 发布记录：阶段 B 第一批（免费资质体检 + 到期提醒）

- 分支：`feat/phase-b-qualification`（基于 `feat/phase-a-foundation` a7fac73）
- 数据库：新增迁移 `20261129_0044`（只插入两个功能开关，默认关闭；不改表结构）
- 默认状态：**上线后对用户不可见**，需要手动打开开关

## 这一批做了什么

| 功能 | 说明 |
| --- | --- |
| 免费资质体检 | 企业画像页下方显示高新技术企业、科技型中小企业、专精特新"小巨人/专精特新"三项自查。每条条件给出：已满足 / 有差距 / 缺信息 / 需人工判断 / 原文未核验，并能展开看政策原文句子。 |
| 到期提醒 | 画像里填了高企证书发证日期或专精特新认定日期的企业，在到期前 180/90/60/30/14/7 天和到期后 30 天内各提醒一次（站内通知；开了通知 worker 时也发邮件）。 |
| 画像新字段 | 资产总额、研发费用总额、科技人员占比、高新技术产品收入占比、高企发证日期、专精特新认定日期。只在填写时才提交，所以先上前端或先上后端都不会让"保存"出错。 |
| 顺带修复 | 证据原文块（机会详情页也在用）此前是深色底+深色字，几乎看不见，已改成浅底。这是 6d577f9 起就存在的老问题。 |

## 安全边界（写进代码和测试里的）

- 只有在政策库里**逐字找到**门槛原文、且原文哈希校验通过时才会判断；找不到就显示"原文未核验"，不猜。
- 页面和接口里永远不出现"符合资格"，固定带免责声明："这是根据企业自填信息做的初步自查，不是认定结论……"
- 只用平台公共政策和本租户自己的政策做依据，看不到别的租户的私有政策，也看不到别家企业。
- `catalog.py` 里的门槛条款**尚未经政策专家复核**，打开给付费客户前请先找人核一遍。

## 门禁结果（本地，均为本分支）

- 后端：全部 pytest 通过（退出码 0），ruff 通过；新增 10 个测试（体检 6 个、提醒 4 个）。
- 迁移：在空库上 upgrade → downgrade -1 → upgrade 均成功，两个开关都是 `enabled_by_default=false`。
- 前端：tsc、lint、18 个单元测试、生产构建、依赖审计（0 个漏洞）全部通过；Chromium 实测徽标与接口一致、原文可读、无页面报错。

## 上线步骤（创始人在服务器上执行）

**顺序：先后端，再网站。**（反过来也不会坏，只是体检区域在后端上线前不会出现。）

1. 按阶段 A 的方式发布后端镜像（`/opt/yance/releases/<新名字>/`，复用 `production.env`），容器启动时会自动跑到迁移 `20261129_0044`。核对：
   ```bash
   docker exec yance-prod-api-1 alembic current
   ```
   应显示 `20261129_0044 (head)`。
2. 确认三份国家级认定办法已入库（否则体检会全部显示"原文未核验"——这是安全的，但没用）：
   ```sql
   select title, status, (select max(version) from policy_versions v where v.policy_id = p.id) as latest_version
   from policies p
   where title like '%高新技术企业认定管理办法%'
      or title like '%科技型中小企业评价办法%'
      or title like '%优质中小企业梯度培育管理暂行办法%';
   ```
3. 先只给自己的测试租户打开体检，看一遍真实效果（需要平台管理员令牌，令牌不要发到聊天里）：
   ```bash
   curl -X PUT https://<API 域名>/api/v1/admin/feature-flags/qualification_checkup/tenants/<租户ID> \
     -H "Authorization: Bearer $ADMIN_TOKEN" -H "Content-Type: application/json" \
     -d '{"enabled": true, "reason": "founder pilot"}'
   ```
4. 没问题再对所有人打开免费体检：
   ```bash
   curl -X PUT https://<API 域名>/api/v1/admin/feature-flags/qualification_checkup \
     -H "Authorization: Bearer $ADMIN_TOKEN" -H "Content-Type: application/json" \
     -d '{"description": "免费资质体检", "enabled_by_default": true}'
   ```
5. 到期提醒按付费租户逐个打开（同第 3 步，把开关名换成 `qualification_tracking`）。站内通知由 agent-worker 每小时扫描；**邮件**还需要 `notification-worker` 在跑（compose profile `notifications`）。
6. 发布网站（同一分支的 `website/`），打开任一企业画像页，确认"资质体检（免费）"区域出现。

## 回滚

- 只想关掉功能：把第 3/4 步的 `enabled` / `enabled_by_default` 改成 `false`，立即生效，不用重新部署。
- 回滚后端镜像：迁移 0044 只是数据插入，旧镜像可以直接在 0044 的库上运行；如需回退迁移，执行 `alembic downgrade 20261117_0043`（只删除两行开关数据）。

## 已知限制

- 三项资质的判断规则是按 2016 版高企认定办法、科技型中小企业评价办法、2022 版优质中小企业梯度培育办法写的；地方配套条件（各省市加分项、地方小巨人）不在本批范围。
- 高企研发占比按"最近一年营收"选档，三年口径、境内研发占比 60% 等细节标为"需人工判断"。
- 提醒的到期日是"发证日期 + 3 年"估算，消息里写明以证书为准。
