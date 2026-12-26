"use client";

import { useEffect, useState } from "react";
import { Moon, Sun, Zap } from "lucide-react";

const themes = [
  { id: "light", label: "Light", Icon: Sun },
  { id: "dark", label: "Dark", Icon: Moon },
  { id: "neon", label: "Neon", Icon: Zap },
] as const;

type Theme = (typeof themes)[number]["id"];

function isTheme(value: string | null): value is Theme {
  return themes.some((theme) => theme.id === value);
}

export function ThemeSelector() {
  const [selected, setSelected] = useState<Theme>("light");

  useEffect(() => {
    const saved = window.localStorage.getItem("twiggy-theme");
    const theme = isTheme(saved) ? saved : "light";
    document.documentElement.dataset.theme = theme;
    setSelected(theme);
  }, []);

  function chooseTheme(theme: Theme) {
    document.documentElement.dataset.theme = theme;
    window.localStorage.setItem("twiggy-theme", theme);
    setSelected(theme);
  }

  return (
    <div
      role="group"
      aria-label="Color theme"
      className="inline-flex shrink-0 items-center gap-0.5 rounded-md border border-hairline bg-paper p-0.5"
    >
      {themes.map(({ id, label, Icon }) => (
        <button
          key={id}
          type="button"
          title={`${label} theme`}
          aria-label={`${label} theme`}
          aria-pressed={selected === id}
          onClick={() => chooseTheme(id)}
          className={`inline-flex h-7 w-7 items-center justify-center rounded transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent ${
            selected === id
              ? "bg-surface text-accent shadow-sm"
              : "text-muted hover:bg-surface/70 hover:text-ink"
          }`}
        >
          <Icon className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      ))}
    </div>
  );
}
