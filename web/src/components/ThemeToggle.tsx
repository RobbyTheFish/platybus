import { useTheme } from "../theme/context";
import { Icon } from "./Icon";

export function ThemeToggle({ showLabel = false }: { showLabel?: boolean }) {
  const { theme, toggle } = useTheme();
  const next = theme === "dark" ? "light" : "dark";
  return (
    <button
      type="button"
      className="btn btn-ghost theme-toggle"
      onClick={toggle}
      aria-label={`Switch to ${next} theme`}
      title={`Switch to ${next} theme`}
    >
      <Icon name={theme === "dark" ? "sun" : "moon"} />
      {showLabel ? <span>{theme === "dark" ? "Light theme" : "Dark theme"}</span> : null}
    </button>
  );
}
