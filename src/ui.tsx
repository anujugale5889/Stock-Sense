import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import Icon, { type IconName } from "./Icon";
import { formatNumber, type Theme } from "./workspace";

export function Logo({ theme = "emerald-dark" }: { theme?: Theme }) {
  return (
    <span className="brand-mark" aria-hidden="true">
      <img
        src={`${import.meta.env.BASE_URL}logos/${theme}.png`}
        alt=""
        width={42}
        height={42}
        decoding="async"
      />
    </span>
  );
}

export function PanelTitle({
  eyebrow,
  title,
  action,
}: {
  eyebrow?: string;
  title: string;
  action?: ReactNode;
}) {
  return (
    <div className="panel-heading">
      <div>
        {eyebrow && <span className="eyebrow">{eyebrow}</span>}
        <h2>{title}</h2>
      </div>
      {action}
    </div>
  );
}

export function PageHeading({
  eyebrow,
  title,
  subtitle,
  action,
}: {
  eyebrow: string;
  title: string;
  subtitle: string;
  action?: ReactNode;
}) {
  return (
    <section className="page-heading">
      <div>
        <span className="eyebrow accent">
          <i />
          {eyebrow}
        </span>
        <h1>{title}</h1>
        <p>{subtitle}</p>
      </div>
      {action}
    </section>
  );
}

export function Badge({ tone, children }: { tone: string; children?: ReactNode }) {
  return (
    <span className={`badge tone-${tone.toLowerCase()}`}>
      <i />
      {children ?? tone}
    </span>
  );
}

export function Action({
  children,
  icon,
  onClick,
  primary,
  disabled,
  type = "button",
}: {
  children: ReactNode;
  icon?: IconName;
  onClick?: () => void;
  primary?: boolean;
  disabled?: boolean;
  type?: "button" | "submit";
}) {
  return (
    <button
      type={type}
      className={`button ${primary ? "primary" : "secondary"}`}
      onClick={onClick}
      disabled={disabled}
    >
      {children}
      {icon && <Icon name={icon} size={16} />}
    </button>
  );
}

export function Empty({
  title,
  text,
  action,
  icon = "search",
}: {
  title: string;
  text: string;
  action?: ReactNode;
  icon?: IconName;
}) {
  return (
    <div className="empty">
      <span className="glyph">
        <Icon name={icon} />
      </span>
      <strong>{title}</strong>
      <p>{text}</p>
      {action}
    </div>
  );
}

export function Modal({
  title,
  eyebrow,
  close,
  children,
  variant = "",
}: {
  title: string;
  eyebrow?: string;
  close: () => void;
  children: ReactNode;
  variant?: string;
}) {
  const id = useId();
  const ref = useRef<HTMLDialogElement>(null);
  const [closing, setClosing] = useState(false);
  const closingTimer = useRef<number | undefined>(undefined);
  useLayoutEffect(() => {
    const dialog = ref.current!;
    const previous = document.activeElement;
    if (!dialog.open) dialog.showModal();
    (
      dialog.querySelector<HTMLElement>("[data-initial-focus]") ??
      dialog.querySelector<HTMLElement>(".modal-close")
    )?.focus();
    return () => {
      if (dialog.open) dialog.close();
      if (previous instanceof HTMLElement && previous.isConnected)
        previous.focus({ preventScroll: true });
      window.clearTimeout(closingTimer.current);
    };
  }, []);
  function dismiss() {
    if (closingTimer.current !== undefined) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      close();
      return;
    }
    setClosing(true);
    closingTimer.current = window.setTimeout(close, 150);
  }
  return (
    <dialog
      ref={ref}
      className={`modal ${variant}${closing ? " is-closing" : ""}`}
      aria-labelledby={id}
      onCancel={(event) => {
        event.preventDefault();
        dismiss();
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget) {
          const box = event.currentTarget.getBoundingClientRect();
          if (
            event.clientX < box.left ||
            event.clientX > box.right ||
            event.clientY < box.top ||
            event.clientY > box.bottom
          )
            dismiss();
        }
      }}
    >
      <div className="modal-heading">
        <div>
          {eyebrow && <span className="eyebrow accent">{eyebrow}</span>}
          <h2 id={id}>{title}</h2>
        </div>
        <button className="icon-button modal-close" onClick={dismiss} aria-label={`Close ${title}`}>
          <Icon name="close" size={17} />
        </button>
      </div>
      {children}
    </dialog>
  );
}

export function Count({
  value,
  decimals = 0,
  suffix = "",
}: {
  value: number;
  decimals?: number;
  suffix?: string;
}) {
  const ref = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const element = ref.current;
    if (!element || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    let frame: number;
    let start: number | undefined;
    const animate = (now: number) => {
      start ??= now;
      const t = Math.min((now - start) / 530, 1);
      const n = value * (1 - Math.pow(1 - t, 3));
      element.textContent = `${decimals ? n.toFixed(decimals) : formatNumber(Math.round(n))}${suffix}`;
      if (t < 1) frame = requestAnimationFrame(animate);
    };
    frame = requestAnimationFrame(animate);
    return () => cancelAnimationFrame(frame);
  }, [value, decimals, suffix]);
  const text = `${decimals ? value.toFixed(decimals) : formatNumber(value)}${suffix}`;
  return (
    <>
      <span className="sr-only">{text}</span>
      <span aria-hidden="true" ref={ref}>
        {text}
      </span>
    </>
  );
}
