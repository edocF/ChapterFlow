import { useRef, type FormEvent, type KeyboardEvent, type ReactNode } from "react";

type RoleComposerProps = {
  id: string;
  label: string;
  placeholder: string;
  value: string;
  receiver: string;
  actionLabel: string;
  disabled?: boolean;
  onChange: (value: string) => void;
  onSubmit: () => void;
  extra?: ReactNode;
};

export function RoleComposer({
  id,
  label,
  placeholder,
  value,
  receiver,
  actionLabel,
  disabled = false,
  onChange,
  onSubmit,
  extra,
}: RoleComposerProps) {
  const composing = useRef(false);

  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    if (disabled || !value.trim()) return;
    onSubmit();
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== "Enter" || event.shiftKey || composing.current || event.nativeEvent.isComposing) return;
    event.preventDefault();
    submit();
  };

  return (
    <form className="role-composer" onSubmit={submit}>
      <label htmlFor={id}>{label}</label>
      {extra}
      <textarea
        id={id}
        rows={3}
        value={value}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={onKeyDown}
        onCompositionStart={() => { composing.current = true; }}
        onCompositionEnd={() => { composing.current = false; }}
      />
      <div className="role-composer-actions">
        <span>接收：{receiver}</span>
        <button type="submit" className="primary-button" disabled={disabled || !value.trim()}>{actionLabel}</button>
      </div>
    </form>
  );
}
