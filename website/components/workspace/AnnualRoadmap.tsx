"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import flow from "@/components/workspace/CoreWorkflow.module.css";
import content from "@/components/workspace/WorkspaceContent.module.css";
import api, { type AnnualRoadmap as Roadmap, type RoadmapItem, type RoadmapSource } from "@/lib/api";

const SOURCE: Record<RoadmapSource, { label: string; tone: "success" | "warning" | "info" | "neutral" }> = {
  official: { label: "官方截止", tone: "info" },
  obligation: { label: "资质义务", tone: "info" },
  internal: { label: "我方计划", tone: "neutral" },
  estimated: { label: "估算", tone: "warning" },
  suggested: { label: "建议", tone: "neutral" },
};

function href(item: RoadmapItem): string | null {
  if (!item.entity_id) return null;
  if (item.entity_type === "application") return `/applications/${item.entity_id}`;
  if (item.entity_type === "opportunity") return `/opportunities/${item.entity_id}`;
  return null;
}

/** Next 12 months of dates already on record. Hidden when the feature is off. */
export default function AnnualRoadmap({ companyId, refreshKey }: { companyId: string; refreshKey: number }) {
  const [roadmap, setRoadmap] = useState<Roadmap | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .getAnnualRoadmap(companyId)
      .then((data) => {
        if (!cancelled) setRoadmap(data);
      })
      .catch(() => {
        if (!cancelled) setRoadmap(null);
      });
    return () => {
      cancelled = true;
    };
  }, [companyId, refreshKey]);

  if (!roadmap) return null;

  return (
    <section className={content.section} aria-labelledby="annual-roadmap-title">
      <div className={content.sectionHeading}>
        <h2 id="annual-roadmap-title">未来 12 个月</h2>
      </div>
      <div className={content.card}>
        <p className={content.cardIntro}>
          汇总已记录的申报日期、政策截止日和资质事项。各地申报通知以发布部门为准。
        </p>
        {roadmap.items.length === 0 ? (
          <p className={content.meta}>
            暂无日期。填写资质认定日期、或从政策机会创建申报后，这里会自动出现。
          </p>
        ) : (
          <div className={flow.criteriaList}>
            {roadmap.items.map((item) => {
              const link = href(item);
              return (
                <div className={flow.criterion} key={`${item.kind}:${item.entity_id ?? item.title}:${item.date}`}>
                  <div>
                    <strong>
                      {item.date}　{link ? <Link className={flow.link} href={link}>{item.title}</Link> : item.title}
                    </strong>
                    <p>{item.detail}</p>
                    {item.source_url && <a className={flow.link} href={item.source_url} target="_blank" rel="noreferrer">查看依据</a>}
                  </div>
                  <div className={flow.inlineMeta}>
                    <Badge tone={SOURCE[item.source].tone}>{SOURCE[item.source].label}</Badge>
                    {item.review_status === "draft" && <Badge tone="warning">未经专家复核</Badge>}
                  </div>
                </div>
              );
            })}
          </div>
        )}
        {!!roadmap.obligations_pending?.length && (
          <div className={flow.criteriaList}>
            <h3>待确认日期</h3>
            {roadmap.obligations_pending.map(item => (
              <div className={flow.criterion} key={item.title}>
                <div>
                  <strong>{item.title}</strong>
                  <p>{item.detail}</p>
                  {item.source_url && <a className={flow.link} href={item.source_url} target="_blank" rel="noreferrer">查看依据</a>}
                </div>
                {item.review_status === "draft" && <Badge tone="warning">未经专家复核</Badge>}
              </div>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
