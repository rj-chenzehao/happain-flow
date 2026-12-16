import { DEFAULT_LOCALE, type Locale } from "./locale";
import { zhCN } from "./locales/zh-CN";

export async function detectLocaleServer(): Promise<Locale> {
  return DEFAULT_LOCALE;
}

export async function getI18n(_localeOverride?: string) {
  return { locale: DEFAULT_LOCALE, t: zhCN };
}
