# 给 Codex 的命令：衍策引擎新业务

> 用法：在项目根目录对 Codex 说"读取并执行 docs/prompts/codex-new-business-kickoff.md"。
> 方案全文：`docs/strategy/new-business/plan.md`；产品订阅化方案：`docs/product/tech-enterprise-os-plan.md`。

你在衍策引擎仓库（/Users/shajindi/yance-backup/yance）工作。目标：把现在只有 99 元政策机会扫描的产品，扩展成 5 条新业务（B1 申报材料工作稿包、B2 奖补兑现清单、B3 专业服务转介、B4 选址落户政策对比、B5 政策匹配 API / 白标）。公司只有创始人一个人，交付必须以客户自助和自动化为主。

## 铁律

1. 只在 `feat/<名字>` 分支上工作，从 `feat/local-dev` 拉出；绝不推送 `main`（会触发旧的全量自动部署），不改 release 分支。
2. 不碰生产：不登录服务器、不读 `.env.prod`、不改生产数据库、不发起真实支付。需要生产数据时，写好只读命令交给创始人执行。上线由创始人按 `docs/releases/` 的流程执行，你负责写发布记录和回退命令。
3. 不伪造：不编造政策、条款、日期、金额、企业、客户反馈或市场数字。测试数据必须标明"合成"。找不到原文就显示"原文未核验"。
4. 不夸大：页面和文案不出现准确率、通过率、"包过"、"保证获批"、"可获得 X 万元"。只显示政策原文中的金额表述。
5. 花钱先问：接入任何付费服务（短信、工商数据、OCR、云资源）之前，先报创始人"月费 + 用途 + 免费替代方案"。
6. 不做需要执业资格的事：会计师事务所的审计和鉴证、专利代理、税务鉴证、证券投资咨询，一律通过 B3 转介。
7. 每条业务先写设计页 `docs/strategy/new-business/<编号>-<名字>.md`（数据模型、接口、页面、功能开关、测试清单、单份交付的模型成本），**创始人确认后再写代码**。
8. 每个功能放在功能开关后面，默认关闭；数据库迁移必须可回退；改了接口要重新生成 `yance-ai/docs/openapi.json`。
9. 测试先行：先写会失败的测试，确认失败，再实现。凡是涉及多租户、机构、授权分享的地方，必须有跨租户隔离测试。
10. 完成标准：运行 `/Users/shajindi/yance-backup/yance-gates.sh` 全部通过；提交说明写清楚改了什么、为什么、单份交付或单企业每月的模型成本估算。
11. 每条业务完成后：写 `docs/releases/<日期>-<名字>.md`（上线步骤、开关、回退）；更新 `docs/weekly/<日期>.md`（完成事项附提交 SHA、门禁状态、创始人待办、需要拍板的决定）。
12. 需要创始人决定的事（价格、城市范围、法务、专家、合作机构、付费服务），停下来列出选项和你的建议，不要替他决定。

## 执行顺序

### 第 1 步：数据可行性结论（不写代码）

1. 读 `docs/strategy/new-business/plan.md` 全文。
2. 读 `docs/strategy/new-business/inventory-*.txt`（创始人在服务器上跑 `data-inventory.sql` 得到的只读盘点结果）。**如果这个文件不存在，停下来，提醒创始人按方案第 5 节先跑盘点，不要猜数据。**
3. 写 `docs/strategy/new-business/feasibility.md`：
   - 每条业务（B1–B5）需要哪些数据，盘点显示够不够；
   - B2 和 B4 首批应该选哪几个城市（只根据盘点里的覆盖数据）；
   - B1 先做哪种资质（默认高企，数据不支持就换）；
   - 每条业务"做 / 试 / 暂缓"的建议和理由；
   - 需要创始人补的数据或决定。
4. 交给创始人确认。

### 第 2 步：B1 申报材料工作稿包（创始人确认第 1 步后）

- 承接现有商品 `APPLICATION_PLAN`（网站上显示为"申报材料工作稿包"，目前标"待开通"）。不要新建重复商品；价格和上架由创始人在后台操作。
- 复用：`yance-ai/app/services/qualifications/`、`RequiredMaterial`、`yance-ai/app/services/documents/`、`Application*` 表和 `yance-ai/app/services/applications/`、`ApplicationArtifact`、`yance-ai/app/services/llm/` 和模型预算、`Order` / `Product` / `Entitlement`。
- 交付物与红线按方案 B1 节执行。重点：
  - 工作稿里的数字只能来自客户已确认的事实，模型输出出现事实层没有的数字就拦截；
  - 要交的文字材料篇目以政策库里申报通知的原文为准，不写死；
  - 实现确定性的数字一致性检查；
  - 客户确认后才能导出。
- 先写设计页，确认后实现。

### 第 3 步：B2 奖补兑现清单

- 复用：`policy_benefits`、`policy_application_windows`、`yance-ai/app/services/funding/amounts.py`、`park_policy_scopes`、`yance-ai/app/services/qualifications/`（含 `roadmap.py` 日历）、`yance-ai/app/services/policy_watch/`。
- 免费显示条数，付费显示明细和 12 个月追踪；付费权益如果需要订阅到期时间，先做 `docs/product/tech-enterprise-os-plan.md` 中的 E0。
- 先写设计页，确认后实现。

### 第 4 步之后

B3 → B4 → B5，顺序按创始人在 `feasibility.md` 上的批复调整。每条都是先设计页、再实现、再发布记录。

现在开始执行第 1 步。
