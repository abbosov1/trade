/**
 * Phase 9.5.2.4: Timezone Conversion & Formatting Utility
 *
 * CRITICAL ARCHITECTURE RULE:
 * UTC remains the canonical internal timestamp standard for all backend APIs,
 * database models, WebSocket envelopes, provider timestamps, JSONL records,
 * bar boundaries, and session manifests.
 *
 * Timezone conversion happens EXCLUSIVELY at UI presentation boundaries.
 * Durations (latency, tick intervals, uptime, collection duration) must NOT be converted.
 */

export type TimezoneId =
  | "Asia/Tashkent"
  | "UTC"
  | "Europe/London"
  | "America/New_York";

export interface TimezoneOption {
  id: TimezoneId;
  label: string;
  shortLabel: string;
  city: string;
  offsetDescription: string;
}

export const SUPPORTED_TIMEZONES: readonly TimezoneOption[] = [
  {
    id: "Asia/Tashkent",
    label: "Tashkent (UZT, UTC+05:00)",
    shortLabel: "UZT (+05:00)",
    city: "Tashkent",
    offsetDescription: "UTC+05:00",
  },
  {
    id: "UTC",
    label: "UTC (UTC+00:00)",
    shortLabel: "UTC (+00:00)",
    city: "UTC",
    offsetDescription: "UTC+00:00",
  },
  {
    id: "Europe/London",
    label: "London (GMT/BST)",
    shortLabel: "London",
    city: "London",
    offsetDescription: "UTC+00:00 / UTC+01:00",
  },
  {
    id: "America/New_York",
    label: "New York (EST/EDT)",
    shortLabel: "New York",
    city: "New York",
    offsetDescription: "UTC-05:00 / UTC-04:00",
  },
] as const;

export const DEFAULT_TIMEZONE: TimezoneId = "Asia/Tashkent";
export const TIMEZONE_STORAGE_KEY = "terminal_timezone_preference";

export function isSupportedTimezone(tz: unknown): tz is TimezoneId {
  return (
    typeof tz === "string" &&
    SUPPORTED_TIMEZONES.some((option) => option.id === tz)
  );
}

export function getTimezoneOption(timezone: TimezoneId): TimezoneOption {
  const match = SUPPORTED_TIMEZONES.find((opt) => opt.id === timezone);
  return match || SUPPORTED_TIMEZONES[0];
}

export function parseToDate(
  input: Date | string | number | null | undefined
): Date | null {
  if (input == null) return null;
  if (input instanceof Date) {
    return isNaN(input.getTime()) ? null : input;
  }
  if (typeof input === "number") {
    // If under 1e11, assume unix epoch seconds (e.g. 1763384400)
    const ms = input < 1e11 ? input * 1000 : input;
    const d = new Date(ms);
    return isNaN(d.getTime()) ? null : d;
  }
  if (typeof input === "string") {
    const trimmed = input.trim();
    if (!trimmed) return null;
    const d = new Date(trimmed);
    return isNaN(d.getTime()) ? null : d;
  }
  return null;
}

// In-memory cache for Intl.DateTimeFormat instances
const formatterCache = new Map<string, Intl.DateTimeFormat>();

function getFormatter(
  timeZone: string,
  options: Intl.DateTimeFormatOptions
): Intl.DateTimeFormat {
  const key = `${timeZone}_${JSON.stringify(options)}`;
  let f = formatterCache.get(key);
  if (!f) {
    f = new Intl.DateTimeFormat("en-US", { ...options, timeZone });
    formatterCache.set(key, f);
  }
  return f;
}

/**
 * Returns the daylight-saving-aware seasonal abbreviation for a given date and timezone.
 * Tashkent: "UZT" (UTC+5 year-round)
 * UTC: "UTC"
 * London: "BST" (British Summer Time) or "GMT" (Greenwich Mean Time)
 * New York: "EDT" (Eastern Daylight Time) or "EST" (Eastern Standard Time)
 */
export function getTimezoneAbbr(date: Date, timezone: TimezoneId): string {
  if (timezone === "Asia/Tashkent") return "UZT";
  if (timezone === "UTC") return "UTC";

  try {
    const fmt = getFormatter(timezone, { timeZoneName: "short" });
    const parts = fmt.formatToParts(date);
    const tzPart = parts.find((p) => p.type === "timeZoneName")?.value;
    if (timezone === "Europe/London") {
      if (tzPart === "GMT+1" || tzPart === "BST") return "BST";
      return "GMT";
    }
    if (tzPart) return tzPart;
  } catch {
    // Fallback if environment lacks ICU data
  }

  const opt = getTimezoneOption(timezone);
  return opt.shortLabel;
}

export interface FormatOptions {
  includeDate?: boolean;
  includeSeconds?: boolean;
  includeTz?: boolean;
  twoDigitYear?: boolean;
}

/**
 * Converts any UTC date or ISO string to the target timezone representation.
 * Handles calendar date rollover across midnight, daylight saving transitions,
 * and standard abbreviations.
 */
export function formatInTimezone(
  dateOrIso: Date | string | number | null | undefined,
  timezone: TimezoneId = DEFAULT_TIMEZONE,
  options: FormatOptions = {}
): string {
  const date = parseToDate(dateOrIso);
  if (!date) return "--";

  const {
    includeDate = true,
    includeSeconds = true,
    includeTz = true,
    twoDigitYear = false,
  } = options;

  const fmt = getFormatter(timezone, {
    year: includeDate ? (twoDigitYear ? "2-digit" : "numeric") : undefined,
    month: includeDate ? "2-digit" : undefined,
    day: includeDate ? "2-digit" : undefined,
    hour: "2-digit",
    minute: "2-digit",
    second: includeSeconds ? "2-digit" : undefined,
    hour12: false,
  });

  const parts = fmt.formatToParts(date);
  const partMap: Record<string, string> = {};
  for (const p of parts) {
    partMap[p.type] = p.value;
  }

  let result = "";
  if (includeDate && partMap.year && partMap.month && partMap.day) {
    result = `${partMap.year}-${partMap.month}-${partMap.day}`;
  }

  const hour = partMap.hour ?? "00";
  const minute = partMap.minute ?? "00";
  const second = partMap.second ?? "00";

  const timeStr = includeSeconds
    ? `${hour}:${minute}:${second}`
    : `${hour}:${minute}`;

  if (result) {
    result += ` ${timeStr}`;
  } else {
    result = timeStr;
  }

  if (includeTz) {
    const abbr = getTimezoneAbbr(date, timezone);
    result += ` ${abbr}`;
  }

  return result;
}

export function formatTimeInTimezone(
  dateOrIso: Date | string | number | null | undefined,
  timezone: TimezoneId = DEFAULT_TIMEZONE,
  includeSeconds = true,
  includeTz = false
): string {
  return formatInTimezone(dateOrIso, timezone, {
    includeDate: false,
    includeSeconds,
    includeTz,
  });
}

export function formatDateInTimezone(
  dateOrIso: Date | string | number | null | undefined,
  timezone: TimezoneId = DEFAULT_TIMEZONE
): string {
  const date = parseToDate(dateOrIso);
  if (!date) return "--";

  const fmt = getFormatter(timezone, {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  });

  const parts = fmt.formatToParts(date);
  const partMap: Record<string, string> = {};
  for (const p of parts) {
    partMap[p.type] = p.value;
  }

  return `${partMap.year}-${partMap.month}-${partMap.day}`;
}

/**
 * Returns a Lightweight Charts timeScale tickMarkFormatter for the given timezone.
 */
export function getChartTickFormatter(timezone: TimezoneId = DEFAULT_TIMEZONE) {
  return (time: number, tickMarkType: number): string => {
    const date = new Date(time * 1000);
    // tickMarkType: 0 = Year, 1 = Month, 2 = DayOfMonth, 3 = Time, 4 = TimeWithSeconds
    if (tickMarkType === 3) {
      return formatInTimezone(date, timezone, {
        includeDate: false,
        includeSeconds: false,
        includeTz: false,
      });
    }
    if (tickMarkType === 4) {
      return formatInTimezone(date, timezone, {
        includeDate: false,
        includeSeconds: true,
        includeTz: false,
      });
    }
    if (tickMarkType === 2) {
      return formatInTimezone(date, timezone, {
        includeDate: true,
        includeSeconds: false,
        includeTz: false,
        twoDigitYear: true,
      });
    }
    return formatDateInTimezone(date, timezone);
  };
}

/**
 * Returns a Lightweight Charts localization timeFormatter for the crosshair tooltip.
 */
export function getChartTooltipFormatter(
  timezone: TimezoneId = DEFAULT_TIMEZONE
) {
  return (time: number): string => {
    const date = new Date(time * 1000);
    return formatInTimezone(date, timezone, {
      includeDate: true,
      includeSeconds: false,
      includeTz: true,
    });
  };
}

export interface MarketSessionInfo {
  id: string;
  name: string;
  utcTime: string;
  localTime: string;
  timezoneAbbr: string;
}

/**
 * Formats canonical trading market session opens in the target timezone:
 * - London Open: 08:00 UTC (13:00 Tashkent)
 * - London / NY Overlap: 13:30 UTC (18:30 Tashkent)
 * - NYSE Regular Open: 14:30 UTC (19:30 Tashkent)
 */
export function getMarketSessionSchedule(
  referenceDate?: Date | string | null,
  timezone: TimezoneId = DEFAULT_TIMEZONE
): MarketSessionInfo[] {
  const baseDate = parseToDate(referenceDate) || new Date();
  const year = baseDate.getUTCFullYear();
  const month = baseDate.getUTCMonth();
  const day = baseDate.getUTCDate();

  const sessions = [
    { id: "london_open", name: "London Open", utcHour: 8, utcMinute: 0 },
    {
      id: "london_ny_overlap",
      name: "London / NY Overlap",
      utcHour: 13,
      utcMinute: 30,
    },
    { id: "nyse_open", name: "NYSE Open", utcHour: 14, utcMinute: 30 },
  ];

  return sessions.map((s) => {
    const utcDate = new Date(
      Date.UTC(year, month, day, s.utcHour, s.utcMinute, 0)
    );
    const localTime = formatInTimezone(utcDate, timezone, {
      includeDate: false,
      includeSeconds: false,
      includeTz: false,
    });
    const tzAbbr = getTimezoneAbbr(utcDate, timezone);
    const pad = (n: number) => String(n).padStart(2, "0");
    const utcTime = `${pad(s.utcHour)}:${pad(s.utcMinute)} UTC`;

    return {
      id: s.id,
      name: s.name,
      utcTime,
      localTime,
      timezoneAbbr: tzAbbr,
    };
  });
}
