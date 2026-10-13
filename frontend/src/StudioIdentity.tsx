import { useEffect, useRef } from "react";
import type { ReactNode } from "react";
import { X } from "lucide-react";
export type CatState =
  | "welcome"
  | "waiting"
  | "analysis"
  | "editing"
  | "render"
  | "success"
  | "error"
  | "library"
  | "captions";
export function StudioCat({
  state = "welcome",
  small = false,
}: {
  state?: CatState;
  small?: boolean;
}) {
  const busy = ["analysis", "render"].includes(state);
  return (
    <svg
      className={`studio-cat ${small ? "small" : ""} cat-${state}`}
      viewBox="0 0 240 200"
      fill="none"
      role="img"
      aria-label={`Кот Felinema: ${state}`}
    >
      {!small && (
        <>
          <ellipse cx="120" cy="173" rx="93" ry="10" fill="#32382e" />
          <circle cx="168" cy="61" r="51" fill="#becbaa" opacity=".09" />
          <path
            d="M30 108h19m-9-9v18M201 38h11m-5-5v10"
            stroke="#becbaa"
            opacity=".5"
            strokeWidth="2"
          />
        </>
      )}
      <path
        d="M164 155c24 13 54-13 35-27-12-8-21 3-12 8"
        stroke="#080e0b"
        strokeWidth="15"
        strokeLinecap="round"
      />
      <path
        d="M71 156c-5-25 5-59 21-67h50c23 13 31 49 24 72l-9 6H76Z"
        fill="#101713"
      />
      <path
        d="m72 76-3-54 35 26c14-4 31-3 39 0l35-26-5 55c8 36-10 54-51 55-37 0-58-15-50-56Z"
        fill="#101713"
      />
      <path
        d="m79 37 5 29 13-13m63-16-4 29-13-13"
        fill="#e9b19b"
        opacity=".65"
      />
      {state === "waiting" ? (
        <path
          d="m89 87 17 3m31 0 17-3"
          stroke="#becbaa"
          strokeWidth="3"
          strokeLinecap="round"
        />
      ) : (
        <>
          <ellipse cx="99" cy="83" rx="12" ry="10" fill="#becbaa" />
          <ellipse cx="144" cy="83" rx="12" ry="10" fill="#becbaa" />
          <ellipse
            cx={state === "editing" ? 103 : 100}
            cy="83"
            rx="3"
            ry="9"
            fill="#101713"
          />
          <ellipse
            cx={state === "editing" ? 148 : 145}
            cy="83"
            rx="3"
            ry="9"
            fill="#101713"
          />
        </>
      )}
      <path d="m116 99 6 5 6-5" fill="#e9b19b" />
      <path
        d="M122 104v5m0 0q-7 5-11 0m11 0q7 5 11 0M85 102l-26-4m26 11-25 4m98-11 25-4m-25 11 25 4"
        stroke="#82907d"
        strokeWidth="1.5"
        strokeLinecap="round"
      />
      <path
        d="M87 153v15m14-13v13m39-13v13m15-15v15"
        stroke="#2d352d"
        strokeWidth="2"
      />
      {busy && (
        <g className="cat-orbit">
          <circle cx="183" cy="49" r="17" fill="#e9b19b" />
          <path d="m178 49 4 4 7-9" stroke="#20291f" strokeWidth="2" />
        </g>
      )}
      {state === "success" && (
        <path
          d="m165 142 9 9 19-22"
          stroke="#becbaa"
          strokeWidth="5"
          strokeLinecap="round"
        />
      )}
      {state === "captions" && (
        <g>
          <rect x="82" y="143" width="80" height="28" rx="6" fill="#e9e3d5" />
          <path d="M91 154h59m-59 8h40" stroke="#485144" strokeWidth="3" />
        </g>
      )}
      {state === "error" && (
        <>
          <circle cx="179" cy="144" r="16" fill="#e9b19b" />
          <path d="M179 135v10m0 6v1" stroke="#232920" strokeWidth="3" />
        </>
      )}
    </svg>
  );
}
export function Empty({
  title,
  children,
  state = "library",
}: {
  title: string;
  children?: ReactNode;
  state?: CatState;
}) {
  return (
    <div className="empty">
      <StudioCat state={state} />
      <h3>{title}</h3>
      <p>{children}</p>
    </div>
  );
}
export function Modal({
  title,
  children,
  onClose,
  wide = false,
  error,
  onDismissError,
}: {
  title: string;
  children: ReactNode;
  onClose: () => void;
  wide?: boolean;
  error?: string;
  onDismissError?: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = ref.current;
    const opener = document.activeElement as HTMLElement | null;
    element?.showModal();
    return () => {
      element?.close();
      opener?.focus();
    };
  }, []);
  return (
    <dialog
      ref={ref}
      className={`modal ${wide ? "wide" : ""}`}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onClick={(event) => {
        if (event.target === ref.current) onClose();
      }}
      aria-label={title}
    >
      <header>
        <div>
          <span className="eyebrow">FELINEMA STUDIO</span>
          <h2>{title}</h2>
        </div>
        <button className="icon-button" onClick={onClose} aria-label="Закрыть">
          <X size={20} />
        </button>
      </header>
      <div className="modal-content">
        {error && (
          <div className="toast error modal-error" role="alert">
            <span>{error}</span>
            <button
              className="icon-button"
              aria-label="Закрыть ошибку"
              onClick={onDismissError}
            >
              <X size={15} />
            </button>
          </div>
        )}
        {children}
      </div>
    </dialog>
  );
}
