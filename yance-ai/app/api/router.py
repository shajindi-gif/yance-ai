from fastapi import APIRouter

from app.api.routes import (
    admin,
    admin_evals,
    agency_delegation,
    agents,
    analytics,
    application_outcomes,
    auth,
    billing,
    commerce,
    companies,
    demo,
    demo_match,
    documents,
    enterprise,
    funding_os,
    funding_pipeline,
    ip_register,
    material_pack,
    park_aggregates,
    payments,
    policies,
    policy_engine,
    qualification_evidence,
    rd_ledger,
    rd_statement,
    recognition,
    reports,
    sms_auth,
    tasks,
    telemetry,
    tenants,
    workflow,
    workspace,
)

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(sms_auth.router)
api_router.include_router(billing.router)
api_router.include_router(admin.router)
api_router.include_router(admin_evals.router)
api_router.include_router(analytics.router)
api_router.include_router(agents.router)
api_router.include_router(tenants.router)
api_router.include_router(agency_delegation.router)
api_router.include_router(park_aggregates.router)
api_router.include_router(companies.router)
api_router.include_router(rd_ledger.router)
api_router.include_router(rd_statement.router)
api_router.include_router(material_pack.router)
api_router.include_router(ip_register.router)
api_router.include_router(qualification_evidence.router)
api_router.include_router(documents.router)
api_router.include_router(enterprise.router)
api_router.include_router(policies.router)
api_router.include_router(workflow.router)
api_router.include_router(application_outcomes.router)
api_router.include_router(commerce.router)
api_router.include_router(payments.router)
api_router.include_router(payments.bank_router)
api_router.include_router(telemetry.router)
api_router.include_router(reports.router)
api_router.include_router(demo.router)
api_router.include_router(demo_match.router)
api_router.include_router(tasks.router)
api_router.include_router(policy_engine.router)
api_router.include_router(funding_os.router)
api_router.include_router(funding_pipeline.router)
api_router.include_router(recognition.router)


api_router.include_router(workspace.router)
