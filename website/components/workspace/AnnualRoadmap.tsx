"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import flow from "@/components/workspace/CoreWorkflow.module.css";
import content from "@/components/workspace/WorkspaceContent.module.css";
import api, { type AnnualRoadmap as Roadmap, type RoadmapItem, type RoadmapSource } from "@/lib/api";

const SOURCE: Record<RoadmapSource, { label: string; tone: "success" | "warning" | "info" | "neutral" }> = {
  official: { label: "官方截止", tone: "info" },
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
          只列出系统里已有的日期：申报任务、已匹配政策的截止日、资质到期估算。各地申报通知以发布部门为准。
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
                  </div>
                  <div className={flow.inlineMeta}>
                    <Badge tone={SOURCE[item.source].tone}>{SOURCE[item.source].label}</Badge>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
}
