import type { Config } from "./api";

export function CourseProposalSource({ course }: { course: Config }) {
  const source = course.evidence?.proposal_source || {};
  const kind = source.kind || (course.method === "local" ? "local_template" : course.method === "api" ? "editor_model" : null);
  const research = course.evidence?.references?.find((entry: Config) => entry.research_id);
  return <div className="notice" aria-label="Источник предложения ниши">
    {kind === "local_template" ? <>
      <strong>Основа: готовый локальный шаблон</strong>
      <p>Тема и стиль составлены из готовых вариантов с учётом вашего текста и измеренной палитры референсов, если они заданы. Данные YouTube и модель редактора не использовались.</p>
    </> : kind === "editor_model" ? <>
      <strong>Основа: модель редактора{source.model ? ` · ${source.model}` : ""}</strong>
      <p>{research
        ? `Использованы сохранённые наблюдения YouTube от ${research.observed_at}, отчёт ${research.research_id}.`
        : "Предложение по вашему брифу и референсам. Сохранённых наблюдений YouTube в этой версии нет."}</p>
    </> : <strong>Источник этой сохранённой версии не указан.</strong>}
    <p className="microcopy">Это основа исходного предложения; последующие правки сохраняются отдельно. Наблюдения и творческая идея не подтверждают спрос, рост или доходность ниши.</p>
  </div>;
}
