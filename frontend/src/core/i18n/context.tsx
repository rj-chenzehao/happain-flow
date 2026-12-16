"use client";

import { createContext, useContext, type ReactNode } from "react";

import { DEFAULT_LOCALE, type Locale } from "./locale";
import type { Translations } from "./locales/types";
import { zhCN } from "./locales/zh-CN";

const chinese = { locale: DEFAULT_LOCALE, t: zhCN, setLocale: () => {} };

export const I18nContext = createContext<{
  locale: Locale;
  t: Translations;
  setLocale: (locale: Locale) => void;
}>(chinese);

export function I18nProvider({
  children,
}: {
  children: ReactNode;
  initialLocale?: Locale;
}) {
  return (
    <I18nContext.Provider value={chinese}>{children}</I18nContext.Provider>
  );
}

export function useI18nContext() {
  return useContext(I18nContext);
}
