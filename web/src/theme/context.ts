import { createContext, useContext } from "react";

export type ThemePreference = "light" | "dark" | "system";
export type ResolvedTheme = "light" | "dark";

export interface ThemeState {
  /** Theme in effect (system preference resolved). */
  theme: ResolvedTheme;
  preference: ThemePreference;
  setPreference: (preference: ThemePreference) => void;
  toggle: () => void;
}

export const ThemeContext = createContext<ThemeState>({
  theme: "light",
  preference: "system",
  setPreference: () => undefined,
  toggle: () => undefined,
});

export function useTheme(): ThemeState {
  return useContext(ThemeContext);
}
