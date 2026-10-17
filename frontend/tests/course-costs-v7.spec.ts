import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";

test("course setup expenses persist across local proposal rejection and reload without calls", async ({ page, request }) => {
  const data = process.env.FELINEMA_COURSE_COSTS_DATA;
  test.skip(!data, "Requires a separate API data directory for synthetic financial receipts");
  const root = resolve(".."), python = resolve(root, ".venv/bin/python");
  const evidence = resolve(root, "docs/demo/v7/course-costs");
  mkdirSync(evidence, { recursive: true });
  const initial = await (await request.get("/api/autotube/channels/main/course/setup-costs")).json();
  expect(initial.local_rule_versions, "Use a fresh isolated API directory").toHaveLength(0);
  // Persist synthetic receipts through the real ledger API. This is an accounting/UI
  // integration fixture, never evidence of an external provider charge or quality.
  const seed = JSON.parse(execFileSync(python, ["-c", `
import json,sys
from pathlib import Path
from autotube.service import AutoTubeService
from autotube.course_costs import proposal_attempt,course_setup_costs
from studio.cloud import BudgetLedger
root=Path(sys.argv[1]);service=AutoTubeService(root,lambda _:None,lambda:[],lambda _:None)
config=service.config();config.budget.paid_operations_approved=False;config.llm.model=''
config.agent_profiles={};config.editorial_review.enabled=False
config.channels[0].niche.proposal_method='local'
config.channels[0].scheduler_enabled=False;config.channels[0].publishing.enabled=False
service.save_config(config.model_dump());ledger=BudgetLedger(root)
for digest,state,confirmed in [('a'*64,'succeeded',30000),('b'*64,'outcome_unknown',None)]:
    with proposal_attempt(service,'main',digest,'openai_compatible','synthetic-browser-fixture'):pass
    row,_=ledger.reserve(request_hash='browser-cost-'+digest,job_id='autotube:course-'+digest,scene_id=None,stage='autotube_editor',provider='openai_compatible',model='synthetic-browser-fixture',endpoint='fixture:no-network',amount_usd=.05,budget_usd=1,channel_id='main')
    ledger.update(row['operation_id'],status=state,confirmed_micros=confirmed)
    service.reserve(.05,'role:course-'+digest,'main')
with service.db() as db:db.execute("UPDATE course_proposal_attempts SET phase='failed',error='Synthetic receipt fixture: unknown acceptance' WHERE operation=?",('b'*64,))
print(json.dumps(course_setup_costs(service,'main')))
`, data!], { cwd: root, encoding: "utf8" }));
  expect(seed.provider_confirmed_spend_usd).toBe(.03);
  expect(seed.provider_unconfirmed_estimate_usd).toBe(.05);
  expect(seed.workflow_reservation_usd).toBe(.1);
  expect(seed.groups.every((group: any) => group.versions.length === 0)).toBe(true);
  const snapshot = () => JSON.parse(execFileSync(python, ["-c", `
import json,sqlite3,sys
from pathlib import Path
root=Path(sys.argv[1]);values={}
for key,path,table in [('provider',root/'provider-ledger.sqlite3','operations'),('workflow',root/'autotube/state.sqlite3','budget')]:
    with sqlite3.connect(path) as db:
        db.row_factory=sqlite3.Row;values[key]=[dict(row) for row in db.execute('SELECT * FROM '+table+' ORDER BY rowid')]
print(json.dumps(values))
`, data!], { cwd: root, encoding: "utf8" }));
  const before = snapshot(), jobsBefore = await (await request.get("/api/jobs")).json();
  const writes: string[] = [];
  page.on("request", req => { if (req.method() === "POST") writes.push(new URL(req.url()).pathname); });
  const open = async () => {
    await page.getByRole("button", { name: "AutoTube", exact: true }).click();
    await page.getByRole("tab", { name: "Каналы и календарь", exact: true }).click();
    await page.getByRole("button", { name: "Ниша и контент", exact: true }).click();
  };
  await page.goto("/"); await open();
  const section = page.getByRole("region", { name: "Расходы настройки курса", exact: true });
  await expect(section).toContainText("Подтверждённая сумма в журнале провайдера: $0.0300");
  await expect(section).toContainText("Неподтверждённые оценки и резервы провайдера: $0.0500");
  await expect(section).toContainText("Внутренний резерв AutoTube: $0.1000");
  await expect(section.getByRole("status")).toContainText("Есть неизвестный исход запроса");
  await section.locator("h3").evaluate(element => element.scrollIntoView({ block: "start" }));
  await page.screenshot({ path: resolve(evidence, "separate-accounting-totals.png"), fullPage: true });
  await section.locator("summary").filter({ hasText: "Исход отправки неизвестен" }).click();
  await expect(section).toContainText("Сохранённой версии для этой операции нет");
  await expect(section).toContainText("подтверждено неизвестно");
  await section.scrollIntoViewIfNeeded();
  await page.screenshot({ path: resolve(evidence, "unknown-without-candidate.png"), fullPage: true });
  await page.getByRole("button", { name: "Предложить нишу и стиль", exact: true }).click();
  await expect(section).toContainText("Локальные правила: 1 сохранённых предложений · $0 внешних API");
  await page.getByRole("button", { name: "Не подходит — предложить другую", exact: true }).click();
  await expect(section).toContainText("Локальные правила: 2 сохранённых предложений · $0 внешних API");
  const count = writes.length;
  await page.reload(); await open();
  await section.getByRole("button", { name: "Обновить расходы подбора", exact: true }).click();
  await expect(section.getByRole("status")).toContainText("Есть неизвестный исход запроса");
  await expect(section).toContainText("Подтверждённая сумма в журнале провайдера: $0.0300");
  expect(writes.slice(count)).toEqual([]);
  expect(snapshot()).toEqual(before);
  expect(await (await request.get("/api/jobs")).json()).toEqual(jobsBefore);
  const after = await (await request.get("/api/autotube/channels/main/course/setup-costs")).json();
  expect(after.local_rule_versions).toHaveLength(2);
  expect(after.local_rule_versions[0].state).toBe("rejected");
  expect(after.unknown_operation_ids).toEqual(seed.unknown_operation_ids);
  expect(writes).toEqual(["/api/autotube/channels/main/niche/propose", "/api/autotube/channels/main/course/reject", "/api/autotube/channels/main/niche/propose"]);
  await section.scrollIntoViewIfNeeded();
  await page.screenshot({ path: resolve(evidence, "rejected-and-reloaded.png"), fullPage: true });
  writeFileSync(resolve(evidence, "result.json"), JSON.stringify({ fixture: "Synthetic persisted financial receipts; no external calls or live billing/quality verification", before: seed, after, financial_rows_unchanged: true, reload_and_refresh_post_count: 0, new_render_jobs: 0, browser_post_paths: writes }, null, 2));
});
