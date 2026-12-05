-- 衍策引擎新业务数据盘点（只读）
-- 用途：判断现有政策库、园区库和经营数据能支撑哪些新业务。
-- 安全：整个脚本在只读事务里执行，最后 ROLLBACK，不会写入任何数据；单条查询超过 60 秒自动中止。
-- 输出里没有企业名称、联系方式等个人或客户信息，只有计数。

BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '60s';

\echo '== 1. 政策库总量（按状态）'
SELECT status, count(*) FROM policies WHERE tenant_id IS NULL GROUP BY status ORDER BY 2 DESC;

\echo '== 2. 公共政策按层级'
SELECT coalesce(level, '(未填)') AS level, count(*) FROM policies
WHERE tenant_id IS NULL AND status IN ('published', 'collected') GROUP BY 1 ORDER BY 2 DESC;

\echo '== 3. 公共政策按省份（前 20）'
SELECT coalesce(province, '(未填)') AS province, count(*) FROM policies
WHERE tenant_id IS NULL AND status IN ('published', 'collected') GROUP BY 1 ORDER BY 2 DESC LIMIT 20;

\echo '== 4. 公共政策按城市（前 20）'
SELECT coalesce(city, '(未填)') AS city, count(*) FROM policies
WHERE tenant_id IS NULL AND status IN ('published', 'collected') GROUP BY 1 ORDER BY 2 DESC LIMIT 20;

\echo '== 5. 按业务主题的覆盖（标题、类型、支持方式命中关键词）'
WITH live AS (
  SELECT * FROM policies WHERE tenant_id IS NULL AND status IN ('published', 'collected')
), topics(topic, pattern) AS (
  VALUES
    ('高新技术企业', '高新技术企业|高企'),
    ('科技型中小企业', '科技型中小企业|科小'),
    ('专精特新/小巨人', '专精特新|小巨人'),
    ('创新型中小企业', '创新型中小企业'),
    ('研发投入/加计扣除', '研发投入|研发费用|加计扣除'),
    ('知识产权/专利', '知识产权|专利|软件著作权'),
    ('人才', '人才|领军|博士后|高层次'),
    ('落户/招商/场地', '落户|招商|入驻|租金|房租|场地|办公用房'),
    ('贴息/贷款/担保', '贴息|贷款|担保|风险补偿|科创贷'),
    ('首台套/首版次', '首台套|首版次|首批次'),
    ('技改/数字化', '技术改造|技改|数字化|智能化'),
    ('上市/挂牌', '上市|挂牌|北交所|科创板'),
    ('认定后奖励', '认定奖励|奖励|奖补'),
    ('科技计划项目', '科技计划|重点研发|项目申报|揭榜')
)
SELECT t.topic,
       count(l.id) AS policies,
       count(l.id) FILTER (WHERE l.deadline >= now()) AS open_deadline,
       count(l.id) FILTER (WHERE l.funding_amount_max IS NOT NULL) AS with_amount,
       count(DISTINCT l.city) AS cities
FROM topics t
LEFT JOIN live l
  ON concat_ws(' ', l.title, l.policy_type, l.support_type, l.funding_type) ~ t.pattern
GROUP BY t.topic ORDER BY policies DESC;

\echo '== 6. 政策质量分级'
SELECT coalesce(quality_grade, '(未评)') AS grade, count(*) FROM policies
WHERE tenant_id IS NULL AND status IN ('published', 'collected') GROUP BY 1 ORDER BY 1;

\echo '== 7. 结构化奖补条目（policy_benefits）按类型'
SELECT coalesce(benefit_type, '(未填)') AS benefit_type, count(*), count(DISTINCT policy_id) AS policies
FROM policy_benefits WHERE tenant_id IS NULL GROUP BY 1 ORDER BY 2 DESC;

\echo '== 8. 申报窗口：总数与未来 12 个月按月分布'
SELECT count(*) AS windows_total,
       count(*) FILTER (WHERE end_date >= current_date) AS windows_open_or_future
FROM policy_application_windows;
SELECT to_char(date_trunc('month', coalesce(end_date, start_date)), 'YYYY-MM') AS month, count(*)
FROM policy_application_windows
WHERE coalesce(end_date, start_date) BETWEEN current_date AND current_date + 365
GROUP BY 1 ORDER BY 1;

\echo '== 9. 采集源健康度'
SELECT count(*) AS sources,
       count(*) FILTER (WHERE enabled AND NOT paused) AS active,
       count(*) FILTER (WHERE last_success_at >= now() - interval '7 days') AS ok_last_7d,
       count(*) FILTER (WHERE consecutive_failures >= 3) AS failing
FROM policy_sources;

\echo '== 10. 园区库'
SELECT coalesce(park_type, '(未填)') AS park_type, coalesce(verification_status, '(未填)') AS verification, count(*)
FROM parks GROUP BY 1, 2 ORDER BY 3 DESC;
SELECT coalesce(review_status, '(未填)') AS review_status, count(*), count(DISTINCT park_id) AS parks, count(DISTINCT policy_id) AS policies
FROM park_policy_scopes GROUP BY 1 ORDER BY 2 DESC;

\echo '== 11. 经营数据：租户、企业、画像'
SELECT count(*) FILTER (WHERE NOT is_demo) AS real_tenants, count(*) FILTER (WHERE is_demo) AS demo_tenants FROM tenants;
SELECT count(*) AS companies FROM companies;
SELECT status, count(*) FROM company_profiles GROUP BY 1 ORDER BY 2 DESC;

\echo '== 12. 经营数据：订单（按商品与状态）'
SELECT product_code, status, count(*), sum(amount) AS amount FROM orders GROUP BY 1, 2 ORDER BY 1, 2;

\echo '== 13. 经营数据：近 30 天行为事件（前 20）'
SELECT name, count(*) FROM analytics_events
WHERE occurred_at >= now() - interval '30 days' GROUP BY 1 ORDER BY 2 DESC LIMIT 20;

\echo '== 14. 企业画像中的行业分布（前 15，只计数）'
SELECT coalesce(industry, '(未填)') AS industry, count(*) FROM companies GROUP BY 1 ORDER BY 2 DESC LIMIT 15;

ROLLBACK;
