import { useEffect, useRef, type ReactNode } from "react";
import { Icon } from "./Icon";

export function errorText(error: unknown) {
  return error instanceof Error ? error.message : "操作失败，请重试";
}

export function ToolSwitch({ checked, disabled, label, onChange }: {
  checked: boolean; disabled: boolean; label: string; onChange: (value: boolean) => void;
}) {
  return <label className="tool-toggle">
    <input type="checkbox" role="switch" checked={checked} aria-label={label}
      disabled={disabled} onChange={event => onChange(event.target.checked)} />
    <span aria-hidden="true" />
  </label>;
}

export function ManagementDialog({ title, className, busy, children, onClose }: {
  title: string; className: string; busy: boolean; children: ReactNode; onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    dialog.querySelector<HTMLElement>("[data-initial-focus]")?.focus();
    return () => dialog.close();
  }, []);
  return <dialog className={`skill-dialog ${className}`} ref={ref} aria-labelledby="skill-dialog-title"
    onCancel={event => { event.preventDefault(); if (!busy) onClose(); }}
    onClick={event => {
      if (busy || event.target !== event.currentTarget) return;
      const rect = event.currentTarget.getBoundingClientRect();
      if (event.clientX < rect.left || event.clientX > rect.right ||
          event.clientY < rect.top || event.clientY > rect.bottom) onClose();
    }}>
    <header>
      <h2 id="skill-dialog-title">{title}</h2>
      <button type="button" className="skill-icon-button" aria-label="关闭" disabled={busy} onClick={onClose}>
        <Icon name="close" width={20} height={20} />
      </button>
    </header>
    {children}
  </dialog>;
}
