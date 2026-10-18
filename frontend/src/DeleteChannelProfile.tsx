import { useState } from "react";
import { Trash2 } from "lucide-react";
import { Modal } from "./StudioIdentity";

export function DeleteChannelProfile({ name, disabled, onDelete }: {
  name: string;
  disabled: boolean;
  onDelete: () => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const close = () => { if (!pending) { setOpen(false); setError(""); } };
  const remove = async () => {
    setPending(true);
    setError("");
    try { await onDelete(); setOpen(false); }
    catch (reason) { setError((reason as Error).message); }
    finally { setPending(false); }
  };
  return <>
    <button className="button subtle" disabled={disabled} onClick={() => setOpen(true)}>
      <Trash2 size={15} />Удалить профиль
    </button>
    {open && <Modal title="Удалить профиль из AutoTube?" onClose={close} error={error} onDismissError={() => setError("")}>
      <p>Локальный профиль «{name}» будет удалён из Felinema. Канал и видео на YouTube останутся.</p>
      <p>История, готовые файлы и учёт расходов сохранятся. Начатый рендер сможет завершиться; новые задания и публикации для этого профиля остановятся.</p>
      <p>Уже принятые YouTube публикации по расписанию останутся в YouTube Studio. Удалённый профиль восстановить нельзя; можно создать новый.</p>
      <div className="dialog-footer">
        <button className="button subtle" disabled={pending} onClick={close}>Отмена</button>
        <button className="button primary" disabled={pending} onClick={() => void remove()}>
          {pending ? "Удаление…" : "Удалить локальный профиль"}
        </button>
      </div>
    </Modal>}
  </>;
}
