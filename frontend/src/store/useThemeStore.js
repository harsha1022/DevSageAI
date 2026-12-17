import { create } from "zustand";

function applyThemeClass(theme) {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  root.classList.toggle("dark", theme === "dark");
}

export const useThemeStore = create((set) => ({
  theme: "dark",
  toggleTheme: () =>
    set((state) => {
      const next = state.theme === "dark" ? "light" : "dark";
      applyThemeClass(next);
      return { theme: next };
    }),
  setTheme: (theme) => {
    applyThemeClass(theme);
    set({ theme });
  },
}));
