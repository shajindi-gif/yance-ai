# 给 Codex 的启动指令：科技企业资质与资金操作系统

> 用法：在项目根目录让 Codex 读取并执行本文件。方案全文见 `docs/product/tech-enterprise-os-plan.md`。

你在衍策引擎仓库（/Users/shajindi/yance-backup/yance）工作，执行 docs/product/tech-enterprise-os-plan.md。

铁律：
1. 只在 feat/<名字> 分支上工作，从 feat/local-dev 拉出；绝不推送 main（会触发旧的全量自动部署），不改 release 分支。
2. 不碰生产：不登录服务器、不读 .env.prod、不改生产数据库、不发起真实支付。上线由创始人按 docs/releases/ 的流程执行，你负责写发布记录和回退命令。
3. 不伪造：不编造政策、条款、日期、金额、企业或客户反馈；测试数据必须标明"合成"。找不到原文就显示"原文未核验"。
4. 不夸大：页面和文案不出现准确率、通过率、"包过"、"保证获批"、"可获得 X 万元"。
5. 花钱先问：接入任何付费服务（短信、工商数据、OCR、云资源）之前，先报创始人"月费 + 用途 + 免费替代"。
6. 每个史诗先写 docs/product/epics/<编号>-<名字>.md 设计页，创始人确认后再写代码。
7. 每个功能放在功能开关后面，默认关闭；数据库迁移必须可回退；改动接口后重新生成 yance-ai/docs/openapi.json。
8. 测试先行：先写会失败的测试，确认失败，再实现。跨租户隔离必须有测试。
9. 完成标准：运行 /Users/shajindi/yance-backup/yance-gates.sh 全部通过；提交说明写清楚改了什么、为什么、单企业每月模型成本估算。
10. 每个史诗完成后：写 docs/releases/<日期>-<名字>.md（含上线步骤、开关、回退）；更新 docs/weekly/<日期>.md（完成事项附提交 SHA、门禁状态、创始人待办、需要拍板的决定）。
11. 遇到需要创始人做决定的事（价格、渠道、法务、专家、付费服务），停下来列出选项和建议，不要自己替他决定。

现在开始：先读 docs/product/tech-enterprise-os-plan.md 第 8、9 节，从第 0 波的 E0 开始，先写设计页给我确认。
