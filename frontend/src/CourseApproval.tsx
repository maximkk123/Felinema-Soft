import type { Config } from "./api";

const methods: Record<string, string> = {
  explicit_user: "Одобрено пользователем",
  explicit_trust_auto_selection: "Принято по сохранённому разрешению на автовыбор",
  not_recorded_legacy: "Исторический профиль: способ одобрения не записан",
};

export function CourseApproval({ course }: { course: Config }) {
  const approval = course.approval;
  return <div aria-label="Происхождение курса" className="microcopy">
    <p>{approval ? (methods[approval.method] || "Способ одобрения неизвестен") : "Эта версия ещё не одобрена."}
      {approval && ` · версия ${approval.version} · ${approval.at}`}</p>
    {course.evidence?.revision_of && <p>Редакция курса версии {course.evidence.revision_of.version}.{!approval && " До отдельного одобрения продолжает действовать прежний курс."}</p>}
  </div>;
}
